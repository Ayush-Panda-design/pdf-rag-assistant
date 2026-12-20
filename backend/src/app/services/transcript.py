"""Which earlier messages belong to the letter currently being drafted. Pure, no database."""

from collections.abc import Sequence
from dataclasses import dataclass

from app.prompt import TranscriptTurn


@dataclass(frozen=True)
class HistoryItem:
    role: str  # "user" | "assistant"
    kind: str | None
    content: str


def pending_letter(history: Sequence[HistoryItem]) -> bool:
    """True when the last reply was a request for more letter details."""
    return (
        bool(history)
        and history[-1].role == "assistant"
        and history[-1].kind == ("letter_needs_info")
    )


def letter_transcript(history: Sequence[HistoryItem], message: str) -> list[TranscriptTurn]:
    """The letter's turns so far plus the new message.

    The letter began at the first message of the trailing run that ends with a needs-info reply;
    anything before the last answer, refusal or finished letter belongs to something else.
    """
    run: list[HistoryItem] = []
    for item in reversed(history):
        if item.role == "assistant" and item.kind != "letter_needs_info":
            break
        run.append(item)
    run.reverse()
    turns = [
        TranscriptTurn(role="user" if i.role == "user" else "assistant", content=i.content)
        for i in run
    ]
    turns.append(TranscriptTurn(role="user", content=message))
    return turns
