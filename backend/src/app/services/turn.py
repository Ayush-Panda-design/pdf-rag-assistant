"""What a responder produces for one chat turn. ChatService persists and returns it."""

from dataclasses import dataclass, field

from app.schemas.chat import CitationView, Kind, LetterSegmentView


@dataclass
class Turn:
    kind: Kind
    text: str
    prompt_version: str
    reason: str = "ok"
    citations: list[CitationView] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    options: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    letter: list[LetterSegmentView] | None = None
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    retrieved: int = 0
    unknown_citations: int = 0
    expanded: int = 0
    drafts: int = 0  # letters only: 2 means the first draft failed its checks
    timings_ms: dict[str, float] = field(default_factory=dict)


def add_tokens(*values: int | None) -> int | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None
