"""Letter drafting: gate, ask the model, enforce what each segment tag allows."""

from collections.abc import Sequence

from app.core.timing import StageTimer
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    LETTER_PROMPT_VERSION,
    LETTER_REFUSAL_TEXT,
    LetterModelOutput,
    TranscriptTurn,
    build_letter_messages,
    render_questions,
)
from app.rag.letters import check_letter, render_letter
from app.schemas.chat import CitationView, LetterSegmentView
from app.services.grounding import ContextProvider, citation_view
from app.services.turn import Turn

_QUERY_CHARS = 1000


class LetterResponder:
    def __init__(self, *, provider: ContextProvider, llm: LLMClient, temperature: float) -> None:
        self._provider = provider
        self._llm = llm
        self._temperature = temperature

    def draft(
        self, *, transcript: Sequence[TranscriptTurn], owner_id: str, document_id: str
    ) -> Turn:
        user_text = "\n".join(t.content for t in transcript if t.role == "user")
        # Retrieve on the user's own words, newest last, so details given later still count.
        context = self._provider.fetch(
            query=user_text[-_QUERY_CHARS:], owner_id=owner_id, document_id=document_id
        )
        turn = Turn(
            kind="insufficient_context",
            text=LETTER_REFUSAL_TEXT,
            prompt_version=LETTER_PROMPT_VERSION,
            reason=context.skip or "ok",
            retrieved=context.retrieved,
            timings_ms=dict(context.timings_ms),
        )
        if context.skip is not None:
            return turn

        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_letter_messages(transcript, context.blocks())
        ]
        timer = StageTimer()
        with timer.stage("llm"):
            response = self._llm.generate_structured(
                messages=messages, schema=LetterModelOutput, temperature=self._temperature
            )
        turn.timings_ms.update(timer.timings_ms)
        turn.model = response.model
        turn.tokens_in = response.tokens_in
        turn.tokens_out = response.tokens_out

        checked = check_letter(response.parsed, context.items, user_text)
        turn.reason = checked.reason
        turn.unknown_citations = len(checked.unknown_ids)

        if checked.status == "needs_info":
            turn.kind = "letter_needs_info"
            turn.questions = checked.questions
            turn.text = render_questions(checked.questions)
        elif checked.status == "ready":
            turn.kind = "letter_ready"
            turn.text = render_letter(checked.segments)
            turn.letter = [
                LetterSegmentView(
                    tag=s.tag, text=s.text, citations=[citation_view(i) for i in s.sources]
                )
                for s in checked.segments
            ]
            seen: dict[str, CitationView] = {}
            for segment in turn.letter:
                for citation in segment.citations:
                    seen.setdefault(citation.source_id, citation)
            turn.citations = list(seen.values())
        return turn
