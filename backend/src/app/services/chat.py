"""One chat turn: route to question answering or letter drafting, then persist and respond."""

import logging
import uuid

from sqlalchemy.orm import Session

from app.rag.ports import Embedder
from app.repositories.conversations import ConversationRepository
from app.repositories.documents import DocumentRepository
from app.schemas.chat import ChatResponse
from app.services.intent import IntentClassifier
from app.services.letters import LetterResponder
from app.services.qa import QAResponder
from app.services.search import ensure_searchable
from app.services.transcript import (
    LETTER_EDIT,
    HistoryItem,
    finished_letter,
    last_was_clarification,
    letter_transcript,
    pending_letter,
    recent_turns,
)
from app.services.turn import Turn, add_tokens

logger = logging.getLogger("app.chat")


def _normalise(text: str) -> str:
    """Case, spacing and trailing punctuation do not make a rewrite worth showing."""
    return " ".join(text.casefold().split()).rstrip("?.! ")


class ChatService:
    def __init__(
        self,
        *,
        session: Session,
        embedder: Embedder,
        classifier: IntentClassifier,
        qa: QAResponder,
        letters: LetterResponder,
    ) -> None:
        self._session = session
        self._documents = DocumentRepository(session)
        self._conversations = ConversationRepository(session)
        self._embedder = embedder
        self._classifier = classifier
        self._qa = qa
        self._letters = letters

    def handle(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        message: str,
        conversation_id: uuid.UUID | None = None,
    ) -> ChatResponse:
        document = self._documents.get(owner_id=owner_id, document_id=document_id)
        ensure_searchable(document, self._embedder)

        history: list[HistoryItem] = []
        if conversation_id is None:
            conversation = self._conversations.create(owner_id=owner_id, document_id=document_id)
        else:
            conversation = self._conversations.get(
                owner_id=owner_id, conversation_id=conversation_id, document_id=document_id
            )
            history = [
                HistoryItem(role=m.role, kind=m.kind, content=m.content)
                for m in self._conversations.list_messages(conversation_id=conversation.id)
            ]

        intent = self._classifier.classify(
            message,
            pending_letter=pending_letter(history),
            finished_letter=finished_letter(history),
            recent=recent_turns(history),
        )
        interpreted_as: str | None = None
        editing = intent.intent == "letter_edit"
        if editing or intent.intent == "letter":
            turn = self._letters.draft(
                transcript=letter_transcript(history, message, editing=editing),
                owner_id=owner_id,
                document_id=str(document_id),
            )
        else:
            turn = self._qa.answer(
                question=intent.standalone_question,
                typed=message,
                owner_id=owner_id,
                document_id=str(document_id),
                allow_clarification=not last_was_clarification(history),
            )
            if _normalise(intent.standalone_question) != _normalise(message):
                interpreted_as = intent.standalone_question

        tokens_in = add_tokens(intent.tokens_in, turn.tokens_in)
        tokens_out = add_tokens(intent.tokens_out, turn.tokens_out)
        reply = self._save(
            conversation.id,
            message,
            turn,
            intent.model,
            tokens_in,
            tokens_out,
            message_kind=LETTER_EDIT if editing else None,
        )
        self._session.commit()

        logger.info(
            "chat_turn",
            extra={
                "ctx": {
                    "document_id": str(document_id),
                    "conversation_id": str(conversation.id),
                    "intent": intent.intent,
                    "kind": turn.kind,
                    "reason": turn.reason,
                    "retrieved": turn.retrieved,
                    "expanded": turn.expanded,
                    "drafts": turn.drafts,
                    "rewritten": interpreted_as is not None,
                    "cited": len(turn.citations),
                    "unknown_citations": turn.unknown_citations,
                    "tokens_in": tokens_in,
                    "tokens_out": tokens_out,
                    "timings_ms": turn.timings_ms,
                }
            },
        )
        return ChatResponse(
            kind=turn.kind,
            answer=turn.text,
            citations=turn.citations,
            questions=turn.questions,
            letter=turn.letter,
            options=turn.options,
            issues=turn.issues,
            interpreted_as=interpreted_as,
            conversation_id=conversation.id,
            message_id=reply,
        )

    def _save(
        self,
        conversation_id: uuid.UUID,
        message: str,
        turn: Turn,
        intent_model: str,
        tokens_in: int | None,
        tokens_out: int | None,
        *,
        message_kind: str | None = None,
    ) -> uuid.UUID:
        self._conversations.add_message(
            conversation_id=conversation_id, role="user", content=message, kind=message_kind
        )
        answerable = {
            "answer": True,
            "letter_ready": True,
            "insufficient_context": False,
            "letter_needs_info": None,
            "letter_rejected": None,
            "clarification": None,
        }[turn.kind]
        saved = self._conversations.add_message(
            conversation_id=conversation_id,
            role="assistant",
            content=turn.text,
            kind=turn.kind,
            citations=[c.model_dump(mode="json") for c in turn.citations],
            answerable=answerable,
            model=turn.model or intent_model,
            prompt_version=turn.prompt_version,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=round(sum(turn.timings_ms.values())),
        )
        return saved.id
