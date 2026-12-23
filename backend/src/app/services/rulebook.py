"""The built-in rule books, searched for the rules a court paper or a letter is about."""

import logging
import re
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.errors import AppError
from app.core.timing import StageTimer
from app.drafting.evidence import PageText, tidy
from app.drafting.rules import Passage, Rule, RuleProposal, accept_rules
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    RULE_PICK_PROMPT_VERSION,
    ContextBlock,
    RulePick,
    build_rule_pick_messages,
)
from app.rag.ports import RetrievedChunk, Retriever
from app.services.turn import generation_record

logger = logging.getLogger("app.rulebook")

_QUERY_CHARS = 700
_PASSAGES = 10  # shown to the model that picks the rules for a court document
_LETTER_PASSAGES = 4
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


class Rulebook:
    """`books` maps the id of each built-in book to its name, `laws` each law in them to where it
    starts; `owner_id` is whose they are."""

    def __init__(
        self,
        *,
        retriever: Retriever,
        books: Mapping[uuid.UUID, str],
        laws: Mapping[str, Rule],
        owner_id: str,
        llm: LLMClient,
    ) -> None:
        self._retriever = retriever
        self._books = books
        self._laws = laws
        self._owner_id = owner_id
        self._llm = llm

    def for_letter(self, query: str) -> list[tuple[str, RetrievedChunk]]:
        """(book, passage), best first. Nothing when the search fails: the letter can still be
        written from the open document."""
        try:
            return self._search(query, _LETTER_PASSAGES)
        except AppError as exc:
            logger.warning("rulebook_search_failed", extra={"ctx": {"error": type(exc).__name__}})
            return []

    def passages(self, query: str) -> tuple[list[Passage], list[ContextBlock]]:
        """What the books say on `query`, for a prompt. Nothing when the search fails."""
        passages = _passages(self.for_letter(query))
        return passages, _blocks(passages)

    def laws(self, titles: Sequence[str]) -> list[Rule]:
        """Those of these laws that the books hold, each with the page it starts on."""
        return [self._laws[title] for title in titles if title in self._laws]

    def rules_for(self, claim: str, *, about: str) -> tuple[list[Rule], dict[str, Any] | None]:
        """The rules that govern a claim, picked knowing what the paper says `about` the person
        claiming (a lecturer is not under the school teachers' rules), and the record of the model
        call that picked them. A failure gives no rules instead of losing the draft."""
        try:
            hits = self._search(claim, _PASSAGES)
            if not hits:
                return [], None
            passages = _passages(hits)
            messages = [
                LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
                for m in build_rule_pick_messages(f"{claim}\n{about}", _blocks(passages))
            ]
            timer = StageTimer()
            with timer.stage("llm"):
                response = self._llm.generate_structured(
                    messages=messages, schema=RulePick, temperature=0.0
                )
        except AppError as exc:
            logger.warning("rule_pick_failed", extra={"ctx": {"error": type(exc).__name__}})
            return [], None
        proposals = [
            RuleProposal(r.source, r.provision, r.states, r.quote) for r in response.parsed.rules
        ]
        rules = accept_rules(proposals, passages)
        logger.info(
            "rules_picked", extra={"ctx": {"proposed": len(proposals), "accepted": len(rules)}}
        )
        record = generation_record(
            kind="rule_pick",
            prompt_version=RULE_PICK_PROMPT_VERSION,
            messages=messages,
            schema=RulePick,
            response=response,
            temperature=0.0,
            latency_ms=timer.timings_ms.get("llm"),
            retrieved_chunk_ids=[chunk.chunk_id for _, chunk in hits],
        )
        return rules, record.as_row()

    def _search(self, query: str, top_k: int) -> list[tuple[str, RetrievedChunk]]:
        query = tidy(query)[:_QUERY_CHARS]
        if not query:
            return []
        found = [
            (name, chunk)
            for book_id, name in self._books.items()
            for chunk in self._retriever.retrieve(
                query=query, document_id=str(book_id), owner_id=self._owner_id, top_k=top_k
            )
        ]
        return sorted(found, key=lambda hit: -hit[1].score)[:top_k]


def _passages(hits: Sequence[tuple[str, RetrievedChunk]]) -> list[Passage]:
    return [
        Passage(f"S{n}", book, chunk.section or book, chunk.page_start, chunk.raw_text)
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
