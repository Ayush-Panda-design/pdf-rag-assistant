"""Replies to messages that are not about what the document says.

Every reply is fixed text from prompt.py, filled in from the app's own records. No model writes any
of it, so it can't contain an invented fact.
"""

from collections.abc import Sequence
from typing import Any

from app.prompt import (
    CHAT_FALLBACK_SUGGESTIONS,
    CHAT_PROMPT_VERSION,
    CHAT_REPLIES,
    CHAT_SUGGESTS,
    ChatIntent,
)
from app.repositories.documents import DocumentRepository
from app.services.turn import Turn
from app.services.usage import UsageService

_MAX_FILES_LISTED = 10


def _pages(count: int | None) -> str:
    if count is None:
        return ""
    return f" ({count} page)" if count == 1 else f" ({count} pages)"


class SmallTalkResponder:
    def __init__(self, *, documents: DocumentRepository, usage: UsageService) -> None:
        self._documents = documents
        self._usage = usage

    def reply(
        self, intent: ChatIntent, *, owner_id: str, document: Any, topics: Sequence[str]
    ) -> Turn:
        values: dict[str, object] = {"filename": document.filename}
        if intent == "about_files":
            values |= {
                "pages": _pages(document.page_count),
                "files": self._files(owner_id, document),
            }
        elif intent == "help_limits":
            values |= self._limits(owner_id)
        options: list[str] = []
        if intent in CHAT_SUGGESTS:
            options = list(topics) or list(CHAT_FALLBACK_SUGGESTIONS)
        return Turn(
            kind="chat",
            text=CHAT_REPLIES[intent].format(**values),
            prompt_version=CHAT_PROMPT_VERSION,
            reason=intent,
            options=options,
        )

    def _files(self, owner_id: str, document: Any) -> str:
        files = self._documents.list_for_owner(owner_id=owner_id)
        if document.built_in and not files:
            return "It is built into the app. You have not uploaded any documents yourself."
        if len(files) == 1 and not document.built_in:
            return "It is the only document you have uploaded."
        lines = [f"You have uploaded {len(files)} document{'' if len(files) == 1 else 's'}:"]
        lines += [f"• {f.filename}{_pages(f.page_count)}" for f in files[:_MAX_FILES_LISTED]]
        if len(files) > _MAX_FILES_LISTED:
            lines.append(f"• and {len(files) - _MAX_FILES_LISTED} more")
        lines.append("\nEach chat is about one document. Pick another in the sidebar to switch.")
        return "\n".join(lines)

    def _limits(self, owner_id: str) -> dict[str, object]:
        usage = self._usage.snapshot(owner_id)
        chat, uploads = usage.chat_per_day, usage.uploads_per_day
        return {
            "chat_left": max(chat.limit - chat.used, 0),
            "chat_limit": chat.limit,
            "uploads_left": max(uploads.limit - uploads.used, 0),
            "uploads_limit": uploads.limit,
            "documents": usage.documents.used,
            "documents_limit": usage.documents.limit,
        }
