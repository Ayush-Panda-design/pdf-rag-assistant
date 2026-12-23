"""The built-in rule books, searched for the rules a court paper or a letter is about."""

import logging
import re
from collections.abc import Mapping, Sequence

from app.core.errors import AppError
from app.core.timing import StageTimer
from app.drafting.evidence import PageText, tidy
from app.drafting.rules import (
    MAX_RULES,
    Passage,
    Rule,
    RuleProposal,
    accept_rules,
    doubts,
    for_another_kind,
)
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    RULE_PICK_PROMPT_VERSION,
    ContextBlock,
    RulePick,
    build_rule_pick_messages,
)
from app.rag.ports import RetrievedChunk
from app.services.book_reader import BookReader
from app.services.turn import GenerationRecord as Record
from app.services.turn import generation_record

logger = logging.getLogger("app.rulebook")

_QUERY_CHARS = 700
_CASE_CHARS = 3000  # of the order, to compare the petitioner with who a rule is for
_TOLD_CHARS = 1000  # of the officer's latest messages about the order
_LETTER_TOKENS = 8000  # of the book, beside the open document or the draft
_DOES_IT_FIT = "Does this rule apply to this case?"
_CLAIM = re.compile(
    r"\b(?:pray|seek|relief|claim|entitle|grievance|sanction|release|regulari|approv)",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.;])\s+")


def claim_in(pages: Sequence[PageText]) -> str:
    """The sentences of a court paper that say what is claimed: the words to search with."""
    sentences = _SENTENCE.split(tidy(" ".join(p.text for p in pages[:6])))
    found = [s for s in sentences if _CLAIM.search(s)] or sentences[-3:]
    return " ".join(found)[:_QUERY_CHARS]


def case_in(pages: Sequence[PageText]) -> str:
    """The start of a court paper: who the petitioner is and what the case is about."""
    return tidy(" ".join(p.text for p in pages))[:_CASE_CHARS]


class Rulebook:
    """`laws` maps each law of the built-in books to where it starts."""

    def __init__(self, *, reader: BookReader, laws: Mapping[str, Rule], llm: LLMClient) -> None:
        self._reader = reader
        self._laws = laws
        self._llm = llm

    def for_letter(self, query: str) -> tuple[list[tuple[str, RetrievedChunk]], list[Record]]:
        """(book, passage) in the order of the book, and the records of the model calls that
        chose where to look. Nothing when the search fails: the letter can still be written from the
        open document."""
        try:
            return self._read(query, _LETTER_TOKENS)
        except AppError as exc:
            logger.warning("rulebook_search_failed", extra={"ctx": {"error": type(exc).__name__}})
            return [], []

    def passages(self, query: str) -> tuple[list[Passage], list[ContextBlock], list[Record]]:
        """What the books say on `query`, for a prompt. Nothing when the search fails."""
        found, records = self.for_letter(query)
        passages = _passages(found)
        return passages, _blocks(passages), records

    def laws(self, titles: Sequence[str]) -> list[Rule]:
        """Those of these laws that the books hold, each with the page it starts on."""
        return [self._laws[title] for title in titles if title in self._laws]

    def rules_for(self, claim: str, *, about: str) -> tuple[list[Rule], list[Record]]:
        """The rules that govern a claim, for a draft, and the records of the model calls that
        found them. A failure gives no rules instead of losing the draft."""
        records: list[Record] = []
        try:
            return self._pick(claim, about, records, most=MAX_RULES), records
        except AppError as exc:
            logger.warning("rule_pick_failed", extra={"ctx": {"error": type(exc).__name__}})
            return [], records

    def for_order(self, pages: Sequence[PageText], *, told: str) -> tuple[list[Rule], list[Record]]:
        """Every rule found that a court order comes under, knowing also what the officer `told`.
        Here a failure is an error: to say that there is no such rule would be untrue."""
        records: list[Record] = []
        about = f"{told[-_TOLD_CHARS:]}\n{case_in(pages)}"
        return self._pick(claim_in(pages), about, records, most=None), records

    def _pick(
        self, claim: str, about: str, records: list[Record], *, most: int | None
    ) -> list[Rule]:
        """Picks knowing what is known `about` the case: a lecturer is not under the school
        teachers' rules. A rule that may not fit comes back as a doubt with a question for the
        officer. Every model call is added to `records`."""
        case = f"{claim} {about}"
        found, searched = self._read(case, None)
        records += searched
        found = [f for f in found if not for_another_kind(f[1].section or "", case)]
        if not found:
            return []
        passages = _passages(found)
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_rule_pick_messages(claim, about, _blocks(passages))
        ]
        timer = StageTimer()
        with timer.stage("llm"):
            response = self._llm.generate_structured(
                messages=messages, schema=RulePick, temperature=0.0
            )
        proposals = [
            RuleProposal(
                r.source,
                r.provision,
                r.states,
                r.quote,
                question=(r.question.strip() or _DOES_IT_FIT) if r.fits == "unsure" else "",
            )
            for r in response.parsed.rules
            if r.fits != "no"
        ]
        rules = accept_rules(proposals, passages, most=most)
        logger.info(
            "rules_picked",
            extra={
                "ctx": {
                    "proposed": len(proposals),
                    "accepted": len(rules),
                    "in_doubt": len(doubts(rules)),
                }
            },
        )
        records.append(
            generation_record(
                kind="rule_pick",
                prompt_version=RULE_PICK_PROMPT_VERSION,
                messages=messages,
                schema=RulePick,
                response=response,
                temperature=0.0,
                latency_ms=timer.timings_ms.get("llm"),
                retrieved_chunk_ids=[chunk.chunk_id for _, chunk in found],
            )
        )
        return rules

    def _read(
        self, query: str, max_tokens: int | None
    ) -> tuple[list[tuple[str, RetrievedChunk]], list[Record]]:
        query = tidy(query)
        if not query:
            return [], []
        found: list[tuple[str, RetrievedChunk]] = []
        records: list[Record] = []
        for book in self._reader.books:
            reading = self._reader.read(book, query, max_tokens=max_tokens)
            found += [(book.name, item.chunk) for item in reading.items]
            records += reading.generations
        return found, records


def _passages(hits: Sequence[tuple[str, RetrievedChunk]]) -> list[Passage]:
    return [
        Passage(
            f"S{n}",
            book,
            chunk.section or book,
            chunk.page_start,
            chunk.raw_text,
            chunk.chunk_index,
        )
        for n, (book, chunk) in enumerate(hits, start=1)
    ]


def _blocks(passages: Sequence[Passage]) -> list[ContextBlock]:
    return [
        ContextBlock(p.id, p.page, p.page, p.text, section=p.law, rulebook=p.book) for p in passages
    ]


def laws_in(books: Mapping[str, Mapping[str, tuple[int, str]]]) -> dict[str, Rule]:
    """`books` is, for each book by name, the first page and passage of each of its laws."""
    return {
        law: Rule(book, law, provision="", states="", page=page, excerpt=text, origin="usual")
        for book, laws in books.items()
        for law, (page, text) in laws.items()
    }
