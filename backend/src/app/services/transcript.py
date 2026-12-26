"""Which earlier messages belong to the letter currently being drafted. Pure, no database."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.core.text import gist
from app.prompt import (
    APPEAL_QUESTION,
    FORMAT_QUESTION,
    WHICH_CASE_QUESTION,
    TranscriptTurn,
    render_hand_changes,
    render_told_earlier,
)


@dataclass(frozen=True)
class HistoryItem:
    role: str  # "user" | "assistant"
    kind: str | None
    content: str
    draft_id: uuid.UUID | None = None  # the court document this reply prepared or changed
    order_id: uuid.UUID | None = None  # the court order attached to this message
    typed: str = ""  # the officer's own words in a letter they changed on the screen
    refers_back: bool = False  # the message needs what the officer had told before it


# The letter is still open after these: more details or "try again" continue it.
_OPEN_LETTER = ("letter_needs_info", "letter_rejected")

# Saved as the kind of a user message that changes a finished letter, so later turns can tell it
# apart from the start of a new letter.
LETTER_EDIT = "letter_edit"

RECENT = 6  # messages the router sees with their replies, to resolve "what about the second one?"
_USER_CHARS = 2000  # of each of the user's messages among them
_OLDER_CHARS = 3000  # of what the user wrote before those
_TOLD_CHARS = 8000  # of what the officer told before, for a letter or a court document about it


def without_small_talk(history: Sequence[HistoryItem]) -> list[HistoryItem]:
    """The history without small talk and the messages that led to it, so saying "thanks" in the
    middle of a letter does not lose the letter."""
    kept: list[HistoryItem] = []
    for item in history:
        if item.role == "assistant" and item.kind == "chat":
            if kept and kept[-1].role == "user":
                kept.pop()
            continue
        kept.append(item)
    return kept


def pending_letter(history: Sequence[HistoryItem]) -> bool:
    """True when the last reply asked for letter details or rejected its own draft."""
    return bool(history) and history[-1].role == "assistant" and history[-1].kind in _OPEN_LETTER


def finished_letter(history: Sequence[HistoryItem]) -> bool:
    """True when this conversation has a finished letter that could be edited."""
    return any(i.role == "assistant" and i.kind == "letter_ready" for i in history)


def attached_order(history: Sequence[HistoryItem]) -> uuid.UUID | None:
    """The court order last attached in this conversation."""
    return next((i.order_id for i in reversed(history) if i.order_id is not None), None)


def said_of_order(history: Sequence[HistoryItem], message: str) -> str:
    """What the officer has written since the court order was attached, which may tell more about
    the case than the order does."""
    said = [message]
    for item in reversed(history):
        if item.role == "user":
            said.append(item.content)
        if item.order_id is not None:
            break
    return "\n".join(said[::-1])


def open_draft(history: Sequence[HistoryItem]) -> uuid.UUID | None:
    """The court document the last reply was about: the next message probably completes it."""
    return history[-1].draft_id if history else None


def latest_draft(history: Sequence[HistoryItem]) -> uuid.UUID | None:
    """The court document to change, when it is the last thing written in this conversation."""
    for item in reversed(history):
        if item.draft_id is not None or item.kind == "letter_ready":
            return item.draft_id
    return None


def open_format_question(history: Sequence[HistoryItem]) -> tuple[str, list[str]] | None:
    """The question about a court document's format that is waiting for an answer, and what the
    officer has written towards it so far; None if the last reply was something else."""
    if not history or not _asks_format(history[-1]):
        return None
    said: list[str] = []
    for item in reversed(history):
        if item.role == "user":
            said.append(item.content)
        elif not (_asks_format(item) or _asks_which_case(item)):
            break
    return history[-1].content, said[::-1]


def _asks_format(item: HistoryItem) -> bool:
    return item.kind == "clarification" and item.content in (FORMAT_QUESTION, APPEAL_QUESTION)


def _asks_which_case(item: HistoryItem) -> bool:
    return item.kind == "clarification" and item.content == WHICH_CASE_QUESTION


def _still_open(item: HistoryItem) -> bool:
    """The reply asked for something: the officer's next message belongs to the same request."""
    return item.kind in _OPEN_LETTER or _asks_format(item) or _asks_which_case(item)


def unclear_request(history: Sequence[HistoryItem]) -> str | None:
    """The request for which the last reply asked whom it is about; None if it asked no such
    thing."""
    if len(history) < 2 or not _asks_which_case(history[-1]) or history[-2].role != "user":
        return None
    return history[-2].content


def older_messages(history: Sequence[HistoryItem]) -> list[str]:
    """What the user wrote before the messages that `recent_turns` gives."""
    return _newest([i.content for i in history[:-RECENT] if i.role == "user"], _OLDER_CHARS)


def told_earlier(history: Sequence[HistoryItem], *, refers_back: bool) -> list[str]:
    """What the officer had written in this chat before the request they are making now, if it
    refers back to that (`refers_back` is about the newest message, which is not in the history).
    A request made in several messages began before the app's first question about it."""
    start = len(history)
    while start and (history[start - 1].role == "user" or _still_open(history[start - 1])):
        start -= 1
    if not (refers_back or any(i.refers_back for i in history[start:])):
        return []
    return _newest([i.content for i in history[:start] if i.role == "user"], _TOLD_CHARS)


def _newest(messages: Sequence[str], limit: int) -> list[str]:
    """The last of these messages that fit the limit, oldest first."""
    kept: list[str] = []
    for text in reversed(messages):
        if limit < 200:  # too little room to say anything
            break
        kept.append(gist(text, limit))
        limit -= len(text)
    return kept[::-1]


def letter_transcript(
    history: Sequence[HistoryItem],
    message: str,
    *,
    editing: bool = False,
    refers_back: bool = False,
) -> list[TranscriptTurn]:
    """The letter's turns so far plus the new message.

    The letter began at the first message of the trailing run of open-letter replies;
    anything before the last answer, refusal or finished letter belongs to something else, unless
    the officer refers back to it ("write a letter for him"): then what they told comes first.

    When editing, the run continues back through the latest finished letter, skipping anything
    said since, to the request that started it. An earlier edit is followed back the same way, so
    the user's original details survive any number of edits. A new letter never follows back.

    What the officer typed into a letter follows it as their own message: it may hold facts, such
    as a corrected date, that they gave nowhere else.
    """
    run: list[HistoryItem] = []
    others: list[HistoryItem] = []  # the officer's messages that are not about this letter itself
    seeking = editing  # looking for the finished letter that is being changed
    for item in reversed(history):
        if seeking:
            if item.role != "assistant" or item.kind != "letter_ready":
                others.append(item)
                continue
            seeking = False
        elif item.role == "assistant" and not _still_open(item):
            break
        run.append(item)
        seeking = item.role == "user" and item.kind == LETTER_EDIT
    others += history[: len(history) - len(run) - len(others)][::-1]
    run.reverse()
    turns: list[TranscriptTurn] = []
    if refers_back or any(i.refers_back for i in run):
        told = _newest([i.content for i in others[::-1] if i.role == "user"], _TOLD_CHARS)
        if told:
            turns.append(TranscriptTurn(role="user", content=render_told_earlier(told)))
    for item in run:
        role: Literal["user", "assistant"] = "user" if item.role == "user" else "assistant"
        turns.append(TranscriptTurn(role=role, content=item.content))
        if item.typed:
            turns.append(TranscriptTurn(role="user", content=render_hand_changes(item.typed)))
    turns.append(TranscriptTurn(role="user", content=message))
    return turns


def recent_turns(history: Sequence[HistoryItem], *, limit: int = RECENT) -> list[TranscriptTurn]:
    """The last few messages, used to resolve follow-ups like "what about the second one?"."""
    return [
        TranscriptTurn(role="user", content=gist(i.content, _USER_CHARS))
        if i.role == "user"
        else TranscriptTurn(role="assistant", content=i.content)
        for i in history[-limit:]
    ]


def last_was_clarification(history: Sequence[HistoryItem]) -> bool:
    """True when the previous assistant reply was a clarifying question, so asking again is off."""
    return bool(history) and history[-1].role == "assistant" and history[-1].kind == "clarification"
