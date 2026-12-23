"""What a responder produces for one chat turn. ChatService persists and returns it."""

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from pydantic import BaseModel

from app.llm.base import LLMMessage, LLMResponse
from app.schemas.chat import CitationView, ClaimView, DraftLink, Kind, LetterSegmentView


@dataclass(frozen=True)
class GenerationRecord:
    """One model call, as stored in the generations table."""

    kind: str  # intent | qa | letter | format_pick | draft_extract
    model: str
    prompt_version: str
    prompt_hash: str
    schema_hash: str
    temperature: float
    retrieved_chunk_ids: list[str]
    outcome: str
    output: dict[str, Any]
    tokens_in: int | None
    tokens_out: int | None
    latency_ms: int | None

    def as_row(self) -> dict[str, Any]:
        return dict(self.__dict__)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def prompt_hash(messages: Sequence[LLMMessage]) -> str:
    """Hash of the system prompt actually sent. The user message (question, sources, date)
    changes every call and is not part of the prompt's identity."""
    return _sha256("\n\n".join(m.content for m in messages if m.role == "system"))


@cache
def schema_hash(schema: type[BaseModel]) -> str:
    return _sha256(json.dumps(schema.model_json_schema(), sort_keys=True))


def generation_record(
    *,
    kind: str,
    prompt_version: str,
    messages: Sequence[LLMMessage],
    schema: type[BaseModel],
    response: LLMResponse[Any],
    temperature: float,
    latency_ms: float | None,
    retrieved_chunk_ids: Sequence[str] = (),
    outcome: str = "ok",
) -> GenerationRecord:
    return GenerationRecord(
        kind=kind,
        model=response.model,
        prompt_version=prompt_version,
        prompt_hash=prompt_hash(messages),
        schema_hash=schema_hash(schema),
        temperature=temperature,
        retrieved_chunk_ids=list(retrieved_chunk_ids),
        outcome=outcome,
        output=response.parsed.model_dump(mode="json"),
        tokens_in=response.tokens_in,
        tokens_out=response.tokens_out,
        latency_ms=round(latency_ms) if latency_ms is not None else None,
    )


@dataclass
class Turn:
    kind: Kind
    text: str
    prompt_version: str
    reason: str = "ok"
    citations: list[CitationView] = field(default_factory=list)
    claims: list[ClaimView] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    options: list[str] = field(default_factory=list)
    rule_question: str | None = None  # draft_ready: whether a rule of the manual applies
    issues: list[str] = field(default_factory=list)
    draft: DraftLink | None = None
    letter: list[LetterSegmentView] | None = None
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    retrieved: int = 0
    unknown_citations: int = 0
    dropped_claims: int = 0  # answer claims removed because they cited no supplied source
    expanded: int = 0
    drafts: int = 0  # letters only: 2 means the first draft failed its checks
    timings_ms: dict[str, float] = field(default_factory=dict)
    generations: list[GenerationRecord] = field(default_factory=list)


def add_tokens(*values: int | None) -> int | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None
