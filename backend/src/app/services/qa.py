"""Question answering: gate, ask the model, verify grounding. Persistence is ChatService's job."""

from app.core.timing import StageTimer
from app.llm.base import LLMClient, LLMMessage
from app.prompt import PROMPT_VERSION, REFUSAL_TEXT, QAModelOutput, build_qa_messages
from app.rag.citations import check_citations
from app.services.grounding import ContextProvider, citation_view
from app.services.turn import Turn


class QAResponder:
    def __init__(self, *, provider: ContextProvider, llm: LLMClient, temperature: float) -> None:
        self._provider = provider
        self._llm = llm
        self._temperature = temperature

    def answer(self, *, question: str, owner_id: str, document_id: str) -> Turn:
        context = self._provider.fetch(query=question, owner_id=owner_id, document_id=document_id)
        turn = Turn(
            kind="insufficient_context",
            text=REFUSAL_TEXT,
            prompt_version=PROMPT_VERSION,
            reason=context.skip or "ok",
            retrieved=context.retrieved,
            timings_ms=dict(context.timings_ms),
        )
        if context.skip is not None:
            return turn

        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_qa_messages(question, context.blocks())
        ]
        timer = StageTimer()
        with timer.stage("llm"):
            response = self._llm.generate_structured(
                messages=messages, schema=QAModelOutput, temperature=self._temperature
            )
        turn.timings_ms.update(timer.timings_ms)
        turn.model = response.model
        turn.tokens_in = response.tokens_in
        turn.tokens_out = response.tokens_out

        checked = check_citations(
            answerable=response.parsed.answerable,
            answer=response.parsed.answer,
            cited_ids=response.parsed.citations,
            context=context.items,
        )
        turn.reason = checked.reason
        turn.unknown_citations = len(checked.unknown_ids)
        if checked.accepted:
            turn.kind = "answer"
            turn.text = checked.answer
            turn.citations = [citation_view(item) for item in checked.sources]
        return turn
