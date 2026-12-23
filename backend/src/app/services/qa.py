"""Question answering: gate, ask the model, verify grounding. Persistence is ChatService's job."""

from app.core.timing import StageTimer
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    CLAIMS_DROPPED_NOTE,
    PROMPT_VERSION,
    REFUSAL_TEXT,
    UNCONFIRMED_TEXT,
    QAModelOutput,
    build_qa_messages,
    qa_output_schema,
    render_nearest,
)
from app.rag.citations import check_claims
from app.rag.clarify import check_clarification
from app.schemas.chat import ClaimView
from app.services.grounding import ContextProvider, citation_view
from app.services.turn import Turn, generation_record


class QAResponder:
    def __init__(self, *, provider: ContextProvider, llm: LLMClient, temperature: float) -> None:
        self._provider = provider
        self._llm = llm
        self._temperature = temperature

    def answer(
        self,
        *,
        question: str,
        typed: str | None = None,
        owner_id: str,
        document_id: str,
        allow_clarification: bool = True,
        today: str | None = None,
    ) -> Turn:
        context = self._provider.fetch(query=question, owner_id=owner_id, document_id=document_id)
        turn = Turn(
            kind="insufficient_context",
            text=REFUSAL_TEXT,
            prompt_version=PROMPT_VERSION,
            reason=context.skip or "ok",
            retrieved=context.retrieved,
            expanded=context.expanded,
            timings_ms=dict(context.timings_ms),
            generations=list(context.generations),
        )
        if context.skip is not None:
            return turn

        laws = {f"L{n}": law for n, law in enumerate(context.laws().items(), start=1)}
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_qa_messages(
                question,
                context.blocks(),
                typed=typed if typed is not None and typed != question else None,
                allow_clarification=allow_clarification,
                today=today,
                laws={law: title for law, (title, _) in laws.items()},
            )
        ]
        timer = StageTimer()
        with timer.stage("llm"):
            response = self._llm.generate_structured(
                messages=messages,
                schema=QAModelOutput,
                temperature=self._temperature,
                constrain=qa_output_schema(
                    context.source_ids(), {law: ids for law, (_, ids) in laws.items()}
                ),
            )
        turn.timings_ms.update(timer.timings_ms)
        turn.model = response.model
        turn.tokens_in = response.tokens_in
        turn.tokens_out = response.tokens_out

        parsed = response.parsed

        def record(outcome: str) -> None:
            turn.generations.append(
                generation_record(
                    kind="qa",
                    prompt_version=PROMPT_VERSION,
                    messages=messages,
                    schema=QAModelOutput,
                    response=response,
                    temperature=self._temperature,
                    latency_ms=timer.timings_ms.get("llm"),
                    retrieved_chunk_ids=context.chunk_ids(),
                    outcome=outcome,
                )
            )

        if allow_clarification:
            clarification = check_clarification(
                answerable=parsed.answerable,
                question=parsed.clarification,
                options=parsed.options,
            )
            if clarification is not None:
                turn.kind = "clarification"
                turn.text = clarification.question
                turn.options = clarification.options
                turn.reason = "clarification"
                record("clarification")
                return turn

        checked = check_claims(
            answerable=parsed.answerable, claims=parsed.claims, context=context.items
        )
        turn.reason = checked.reason
        turn.unknown_citations = len(checked.unknown_ids)
        turn.dropped_claims = checked.dropped
        record(checked.reason)
        if checked.accepted:
            turn.kind = "answer"
            turn.text = checked.answer
            if checked.dropped:
                turn.text += "\n\n" + CLAIMS_DROPPED_NOTE
            turn.citations = [citation_view(item) for item in checked.sources]
            turn.claims = [
                ClaimView(
                    kind=claim.kind,
                    text=claim.text,
                    source_ids=[item.source_id for item in claim.sources],
                )
                for claim in checked.claims
            ]
            return turn
        if checked.reason == "no_valid_citations":
            turn.text = UNCONFIRMED_TEXT
        elif context.closest:
            turn.text = render_nearest([i.chunk.section or "" for i in context.closest])
        turn.citations = [citation_view(item) for item in context.closest]
        return turn
