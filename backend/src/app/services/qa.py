"""Question answering: retrieve, gate, ask the model, verify grounding, persist, respond."""

import logging
import uuid
from collections.abc import Callable
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.core.timing import StageTimer
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    PROMPT_VERSION,
    REFUSAL_TEXT,
    ContextBlock,
    QAModelOutput,
    build_qa_messages,
)
from app.rag.citations import CitationCheck, check_citations
from app.rag.context import ContextItem, build_context
from app.rag.ports import Embedder, RetrievedChunk, Retriever
from app.repositories.conversations import ConversationRepository
from app.repositories.documents import DocumentRepository
from app.schemas.chat import ChatResponse, CitationView
from app.services.search import ensure_searchable

logger = logging.getLogger("app.qa")


class QAService:
    def __init__(
        self,
        *,
        session: Session,
        embedder: Embedder,
        retriever_factory: Callable[[Session], Retriever],
        llm: LLMClient,
        top_k: int,
        min_similarity: float | None,
        context_max_tokens: int,
        temperature: float,
    ) -> None:
        self._session = session
        self._documents = DocumentRepository(session)
        self._conversations = ConversationRepository(session)
        self._embedder = embedder
        self._retriever = retriever_factory(session)
        self._llm = llm
        self._top_k = top_k
        self._min_similarity = min_similarity
        self._context_max_tokens = context_max_tokens
        self._temperature = temperature

    def answer(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        message: str,
        conversation_id: uuid.UUID | None = None,
    ) -> ChatResponse:
        document = self._documents.get(owner_id=owner_id, document_id=document_id)
        ensure_searchable(document, self._embedder)
        if conversation_id is None:
            conversation = self._conversations.create(owner_id=owner_id, document_id=document_id)
        else:
            conversation = self._conversations.get(
                owner_id=owner_id, conversation_id=conversation_id, document_id=document_id
            )

        timer = StageTimer()
        with timer.stage("retrieval"):
            chunks = self._retriever.retrieve(
                query=message,
                document_id=str(document_id),
                owner_id=owner_id,
                top_k=self._top_k,
            )

        reason = "ok"
        model: str | None = None
        tokens_in: int | None = None
        tokens_out: int | None = None
        grounded: CitationCheck | None = None

        if not self._is_relevant(chunks):
            reason = "below_similarity_floor"
        else:
            items = build_context(chunks, max_tokens=self._context_max_tokens)
            if not items:
                reason = "context_empty"
            else:
                with timer.stage("llm"):
                    response = self._llm.generate_structured(
                        messages=self._messages(message, items),
                        schema=QAModelOutput,
                        temperature=self._temperature,
                    )
                model, tokens_in, tokens_out = (
                    response.model,
                    response.tokens_in,
                    response.tokens_out,
                )
                grounded = check_citations(
                    answerable=response.parsed.answerable,
                    answer=response.parsed.answer,
                    cited_ids=response.parsed.citations,
                    context=items,
                )
                reason = grounded.reason

        accepted = grounded is not None and grounded.accepted
        kind: Literal["answer", "insufficient_context"] = (
            "answer" if accepted else "insufficient_context"
        )
        answer_text = grounded.answer if grounded is not None and accepted else REFUSAL_TEXT
        citations = (
            [self._citation(item) for item in grounded.sources]
            if grounded is not None and accepted
            else []
        )

        latency_ms = round(sum(timer.timings_ms.values()))
        self._conversations.add_message(
            conversation_id=conversation.id, role="user", content=message
        )
        saved = self._conversations.add_message(
            conversation_id=conversation.id,
            role="assistant",
            content=answer_text,
            kind=kind,
            citations=[c.model_dump(mode="json") for c in citations],
            answerable=accepted,
            model=model,
            prompt_version=PROMPT_VERSION,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency_ms,
        )
        self._session.commit()

        logger.info(
            "chat_answered",
            extra={
                "ctx": {
                    "document_id": str(document_id),
                    "conversation_id": str(conversation.id),
                    "kind": kind,
                    "reason": reason,
                    "retrieved": len(chunks),
                    "cited": len(citations),
                    "unknown_citations": len(grounded.unknown_ids) if grounded else 0,
                    "tokens_in": tokens_in,
                    "tokens_out": tokens_out,
                    "timings_ms": timer.timings_ms,
                }
            },
        )
        return ChatResponse(
            kind=kind,
            answer=answer_text,
            citations=citations,
            conversation_id=conversation.id,
            message_id=saved.id,
        )

    def _is_relevant(self, chunks: list[RetrievedChunk]) -> bool:
        """No results, or a best match below the similarity floor, means the document most
        likely does not cover the question, so the model is not called at all."""
        if not chunks:
            return False
        if self._min_similarity is None:
            return True
        best = max((c.similarity or 0.0) for c in chunks)
        return best >= self._min_similarity

    @staticmethod
    def _messages(question: str, items: list[ContextItem]) -> list[LLMMessage]:
        blocks = [
            ContextBlock(
                source_id=i.source_id,
                page_start=i.chunk.page_start,
                page_end=i.chunk.page_end,
                text=i.chunk.raw_text,
            )
            for i in items
        ]
        roles: dict[str, Any] = {"system": "system", "user": "user"}
        return [
            LLMMessage(role=roles[m.role], content=m.content)
            for m in build_qa_messages(question, blocks)
        ]

    @staticmethod
    def _citation(item: ContextItem) -> CitationView:
        chunk = item.chunk
        return CitationView(
            source_id=item.source_id,
            chunk_id=chunk.chunk_id,
            page_start=chunk.page_start,
            page_end=chunk.page_end,
            section=chunk.section,
            excerpt=chunk.raw_text,
        )
