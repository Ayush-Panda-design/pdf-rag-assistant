"""Reads a built-in rule book for one question or one letter.

A rule is easily missed by a single search: the general Act and the rules for one kind of college
word the same thing differently, and a provision runs over several passages. So the model first
names the laws that could govern the matter, from the full list of laws in the book, and words the
search as a law would. Every law it names is searched on its own. The likeliest laws are also leafed
through: the model sees how each passage begins and says which to read, which still finds a heading
that the scan garbled. The text before and after the best passages is read too, so that a proviso
is not cut off, and so is a section of the Act that a found rule points to."""

import logging
import re
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from app.core.errors import AppError, ProviderQuotaExhausted
from app.core.timing import StageTimer
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    BOOK_SEARCH_PROMPT_VERSION,
    BOOK_SKIM_PROMPT_VERSION,
    BookSearch,
    BookSkim,
    build_book_search_messages,
    build_book_skim_messages,
)
from app.rag.context import ContextItem, build_expanded_context
from app.rag.ports import NeighbourFetcher, RetrievedChunk, Retriever
from app.services.turn import GenerationRecord, generation_record

logger = logging.getLogger("app.book_reader")

MAX_SEARCHES = 3
MAX_LAWS = 6
_PER_SEARCH = 12
_PER_LAW = 4
_HITS = 16
_SKIMMED_LAWS, _SKIMMED_PASSAGES, _PICKED = 3, 450, 8
_OPENING, _HEADING = 80, 60  # characters shown of how a passage begins, and of each heading in it
_A_HEADING = re.compile(r"\n\s*(\W{0,4}\d{1,3}\W|CHAPTER|SCHEDULE|FORM)")
_READ_AROUND = 10  # the best passages whose surroundings are read as well
_BEFORE, _AFTER = 1, 3
_RRF_K = 60
_CLOSEST = 2
_QUERY_CHARS = 700
_CITED_SECTIONS, _CITED_PASSAGES = 3, 5
_CITED = re.compile(r"\bsection\s*(\d{1,3}(?:\s?-\s?[A-Z])?)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Book:
    id: uuid.UUID
    name: str
    laws: tuple[str, ...]  # the title of every law in it, in the order of the book
    # (Act, section number) to the indexes of its passages, to follow "as provided in Section 6-A"
    provisions: Mapping[tuple[str, str], range] = field(default_factory=dict)
    passages: Mapping[str, range] = field(default_factory=dict)  # the indexes of each law's


@dataclass(frozen=True)
class Reading:
    book: Book
    items: list[ContextItem]
    closest: list[ContextItem]  # the best passage of the likeliest laws, if there is no answer
    retrieved: int
    generations: list[GenerationRecord]
    timings_ms: dict[str, float]


class BookReader:
    """`owner_id` is whose the built-in books are."""

    def __init__(
        self,
        *,
        retriever: Retriever,
        neighbours: NeighbourFetcher,
        llm: LLMClient,
        books: Sequence[Book],
        owner_id: str,
        max_tokens: int,
    ) -> None:
        self._retriever = retriever
        self._neighbours = neighbours
        self._llm = llm
        self._books = {book.id: book for book in books}
        self._owner_id = owner_id
        self._max_tokens = max_tokens

    @property
    def books(self) -> Iterable[Book]:
        return self._books.values()

    def book(self, document_id: str) -> Book | None:
        return self._books.get(uuid.UUID(document_id))

    def read(self, book: Book, need: str, *, max_tokens: int | None = None) -> Reading:
        """What the book holds on `need`: a question, or what a case is about."""
        need = " ".join(need.split())[:_QUERY_CHARS]
        timer = StageTimer()
        with timer.stage("book_search_plan"):
            searches, laws, generation = self._plan(book, need)
        with timer.stage("retrieval"):
            found = self._search(book, [need, *searches], laws)
        with timer.stage("book_skim"):
            picked, skim = self._skim(book, need, laws)
        hits = list({hit.chunk_id: hit for hit in [*picked, *found]}.values())
        with timer.stage("neighbours"):
            around = [*self._cited(book, hits, laws), *self._around(book, hits)]
        items = build_expanded_context(hits, around, max_tokens=max_tokens or self._max_tokens)
        logger.info(
            "book_read",
            extra={
                "ctx": {
                    "searches": len(searches),
                    "laws": len(laws),
                    "hits": len(hits),
                    "passages": len(items),
                }
            },
        )
        closest = _closest(hits, items, laws)
        generations = [g for g in (generation, skim) if g is not None]
        return Reading(book, items, closest, len(hits), generations, dict(timer.timings_ms))

    def _plan(self, book: Book, need: str) -> tuple[list[str], list[str], GenerationRecord | None]:
        """Without the plan the book is still searched with the words as they are."""
        if len(book.laws) < 2:
            return [], [], None
        by_id = {f"L{n}": law for n, law in enumerate(book.laws, start=1)}
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_book_search_messages(need, by_id)
        ]
        timer = StageTimer()
        try:
            with timer.stage("llm"):
                response = self._llm.generate_structured(
                    messages=messages, schema=BookSearch, temperature=0.0
                )
        except ProviderQuotaExhausted:
            raise  # nothing after this can work either: say so
        except AppError as exc:
            logger.warning("book_search_plan_failed", extra={"ctx": {"error": type(exc).__name__}})
            return [], [], None
        plan = response.parsed
        searches = [" ".join(s.split())[:_QUERY_CHARS] for s in plan.searches if s.strip()]
        laws = list(dict.fromkeys(by_id[i] for i in plan.laws if i in by_id))
        record = generation_record(
            kind="book_search",
            prompt_version=BOOK_SEARCH_PROMPT_VERSION,
            messages=messages,
            schema=BookSearch,
            response=response,
            temperature=0.0,
            latency_ms=timer.timings_ms.get("llm"),
        )
        return searches[:MAX_SEARCHES], laws[:MAX_LAWS], record

    def _skim(
        self, book: Book, need: str, laws: Sequence[str]
    ) -> tuple[list[RetrievedChunk], GenerationRecord | None]:
        """The passages the model picks after leafing through the likeliest laws."""
        shown: list[int] = []
        for law in laws[:_SKIMMED_LAWS]:
            indexes = book.passages.get(law, range(0))
            if len(shown) + len(indexes) <= _SKIMMED_PASSAGES:
                shown += indexes
        if not shown:
            return [], None
        passages = {
            c.chunk_index: c
            for c in self._neighbours.fetch_by_index(
                document_id=str(book.id), owner_id=self._owner_id, indices=shown
            )
            if c.chunk_index is not None
        }
        by_law: dict[str, list[tuple[int, str]]] = {}
        for index, passage in sorted(passages.items()):
            by_law.setdefault(passage.section or "", []).append((index, _opening(passage.raw_text)))
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_book_skim_messages(need, by_law)
        ]
        timer = StageTimer()
        try:
            with timer.stage("llm"):
                response = self._llm.generate_structured(
                    messages=messages, schema=BookSkim, temperature=0.0
                )
        except ProviderQuotaExhausted:
            raise
        except AppError as exc:  # the search has its own results
            logger.warning("book_skim_failed", extra={"ctx": {"error": type(exc).__name__}})
            return [], None
        record = generation_record(
            kind="book_skim",
            prompt_version=BOOK_SKIM_PROMPT_VERSION,
            messages=messages,
            schema=BookSkim,
            response=response,
            temperature=0.0,
            latency_ms=timer.timings_ms.get("llm"),
        )
        picked = [i for i in dict.fromkeys(response.parsed.passages) if i in passages]
        return [passages[i] for i in picked[:_PICKED]], record

    def _search(
        self, book: Book, wordings: Sequence[str], laws: Sequence[str]
    ) -> list[RetrievedChunk]:
        """The lists are joined by rank, and the best passage of every named law stays in."""
        wordings = list(dict.fromkeys(w for w in wordings if w))
        lists = [self._find(book, wording, _PER_SEARCH) for wording in wordings]
        by_law: list[list[RetrievedChunk]] = []
        for law in laws:
            of_law = [self._find(book, wording, _PER_LAW, law) for wording in wordings]
            lists += of_law
            by_law.append(_joined(of_law))
        ranked = _joined(lists)
        kept = ranked[:_HITS]
        have = {c.chunk_id for c in kept}
        for best in by_law:
            if best and best[0].chunk_id not in have:
                kept.append(best[0])
                have.add(best[0].chunk_id)
        return kept

    def _find(
        self, book: Book, wording: str, top_k: int, law: str | None = None
    ) -> list[RetrievedChunk]:
        return self._retriever.retrieve(
            query=wording,
            document_id=str(book.id),
            owner_id=self._owner_id,
            top_k=top_k,
            section=law,
        )

    def _cited(
        self, book: Book, hits: Sequence[RetrievedChunk], laws: Sequence[str]
    ) -> list[RetrievedChunk]:
        """Rules often only point to their Act ("fulfils the conditions in Section 6-A"): the
        sections pointed to most, from an Act that the plan named."""
        cited: Counter[range] = Counter()
        for hit in hits:
            for number in dict.fromkeys(re.sub(r"\s", "", n) for n in _CITED.findall(hit.raw_text)):
                spans = [book.provisions.get((law, number)) for law in laws]
                cited.update([next((span for span in spans if span), range(0))])
        del cited[range(0)]  # sections that no named Act has
        read = {hit.chunk_index for hit in hits}
        wanted = [
            index
            for span, _ in cited.most_common(_CITED_SECTIONS)
            for index in span[:_CITED_PASSAGES]
            if index not in read
        ]
        if not wanted:
            return []
        return self._neighbours.fetch_by_index(
            document_id=str(book.id), owner_id=self._owner_id, indices=sorted(set(wanted))
        )

    def _around(self, book: Book, hits: Sequence[RetrievedChunk]) -> list[RetrievedChunk]:
        """The text around the best passages, best first, never running into another law."""
        wanted: dict[int, str | None] = {}
        for hit in hits[:_READ_AROUND]:
            if hit.chunk_index is None:
                continue
            for offset in (*range(1, _AFTER + 1), *range(-1, -_BEFORE - 1, -1)):
                wanted.setdefault(hit.chunk_index + offset, hit.section)
        for known in hits:
            if known.chunk_index is not None:
                wanted.pop(known.chunk_index, None)
        if not wanted:
            return []
        found = self._neighbours.fetch_by_index(
            document_id=str(book.id), owner_id=self._owner_id, indices=sorted(wanted)
        )
        same_law = {
            c.chunk_index: c
            for c in found
            if c.chunk_index is not None and wanted[c.chunk_index] == c.section
        }
        return [same_law[i] for i in wanted if i in same_law]


def _opening(text: str) -> str:
    """How a passage begins, and every numbered heading further down in it."""
    headings = [text[m.start() :].strip()[:_HEADING] for m in _A_HEADING.finditer(text, _OPENING)]
    return " ".join(" | ".join([text.strip()[:_OPENING], *headings[:4]]).split())


def _closest(
    hits: Sequence[RetrievedChunk], items: Sequence[ContextItem], laws: Sequence[str]
) -> list[ContextItem]:
    by_id = {item.chunk.chunk_id: item for item in items}
    best: dict[str, ContextItem] = {}
    for hit in hits:
        if hit.section and hit.section in laws and hit.chunk_id in by_id:
            best.setdefault(hit.section, by_id[hit.chunk_id])
    return list(best.values())[:_CLOSEST]


def _joined(lists: Sequence[Sequence[RetrievedChunk]]) -> list[RetrievedChunk]:
    """Reciprocal rank fusion, as in the search itself: found often and high up comes first."""
    scores: dict[str, float] = {}
    chunks: dict[str, RetrievedChunk] = {}
    for found in lists:
        for rank, chunk in enumerate(found, start=1):
            chunks.setdefault(chunk.chunk_id, chunk)
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1 / (_RRF_K + rank)
    return sorted(chunks.values(), key=lambda c: -scores[c.chunk_id])
