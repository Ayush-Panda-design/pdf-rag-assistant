"""Letter drafting: gate, ask the model, enforce what each segment tag allows."""

from collections.abc import Sequence

from app.core.text import gist
from app.core.timing import StageTimer
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    LETTER_PROMPT_VERSION,
    LETTER_REFUSAL_TEXT,
    LETTER_REJECTED_TEXT,
    LetterModelOutput,
    TranscriptTurn,
    build_letter_messages,
    letter_output_schema,
    render_questions,
)
from app.rag.letters import LetterCheck, check_letter, render_letter
from app.rag.ports import RetrievedChunk
from app.schemas.chat import CitationView, LetterSegmentView
from app.services.grounding import ContextProvider, GroundingContext, citation_view
from app.services.turn import Turn, add_tokens, generation_record

_QUERY_CHARS = 1000
_MAX_DRAFTS = 2  # a rejected draft gets one corrected attempt


class LetterResponder:
    def __init__(self, *, provider: ContextProvider, llm: LLMClient, temperature: float) -> None:
        self._provider = provider
        self._llm = llm
        self._temperature = temperature

    def draft(
        self,
        *,
        transcript: Sequence[TranscriptTurn],
        owner_id: str,
        document_id: str,
        today: str | None = None,
        rules: Sequence[tuple[str, RetrievedChunk]] = (),
    ) -> Turn:
        """`rules` are passages of the rule book on the matter, each with the book's name."""
        user_text = "\n".join(t.content for t in transcript if t.role == "user")
        # Retrieve on the user's own words, newest last, so details given later still count. A long
        # message says at its beginning what the letter is about.
        said = "\n".join(gist(t.content, _QUERY_CHARS) for t in transcript if t.role == "user")
        context = self._provider.fetch(
            query=said[-_QUERY_CHARS:], owner_id=owner_id, document_id=document_id
        )
        turn = Turn(
            kind="insufficient_context",
            text=LETTER_REFUSAL_TEXT,
            prompt_version=LETTER_PROMPT_VERSION,
            reason=context.skip or "ok",
            retrieved=context.retrieved,
            timings_ms=dict(context.timings_ms),
            generations=list(context.generations),
        )
        if context.skip is not None:
            return turn

        context.add_rules(rules)
        checked = self._write(turn, transcript, context, user_text, today)
        turn.reason = checked.reason
        turn.unknown_citations = len(checked.unknown_ids)

        if checked.status == "refused" and checked.reason != "not_in_document":
            turn.kind = "letter_rejected"
            turn.text = LETTER_REJECTED_TEXT
        elif checked.status == "needs_info":
            turn.kind = "letter_needs_info"
            turn.questions = checked.questions
            turn.text = render_questions(checked.questions)
            turn.citations = [citation_view(i) for i in checked.asked_from]
        elif checked.status == "ready":
            turn.kind = "letter_ready"
            turn.text = render_letter(checked.segments)
            turn.issues = checked.issues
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

    def _write(
        self,
        turn: Turn,
        transcript: Sequence[TranscriptTurn],
        context: GroundingContext,
        user_text: str,
        today: str | None,
    ) -> LetterCheck:
        """Draft, check, and redraft once with the reason if the checks reject it.

        The second draft faces exactly the same checks as the first.
        """
        rejected: str | None = None
        while True:
            messages = [
                LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
                for m in build_letter_messages(
                    transcript,
                    context.blocks(),
                    rejected=rejected,
                    today=today,
                    name_laws=context.from_book,
                )
            ]
            timer = StageTimer()
            with timer.stage("llm"):
                response = self._llm.generate_structured(
                    messages=messages,
                    schema=LetterModelOutput,
                    temperature=self._temperature,
                    constrain=letter_output_schema(context.source_ids()),
                )
            turn.drafts += 1
            turn.timings_ms["llm"] = turn.timings_ms.get("llm", 0.0) + timer.timings_ms["llm"]
            turn.model = response.model
            turn.tokens_in = add_tokens(turn.tokens_in, response.tokens_in)
            turn.tokens_out = add_tokens(turn.tokens_out, response.tokens_out)

            # The date line counts as something the user gave: it is the letter's own date.
            known = f"{user_text}\n{today}" if today else user_text
            checked = check_letter(response.parsed, context.items, known)
            turn.generations.append(
                generation_record(
                    kind="letter",
                    prompt_version=LETTER_PROMPT_VERSION,
                    messages=messages,
                    schema=LetterModelOutput,
                    response=response,
                    temperature=self._temperature,
                    latency_ms=timer.timings_ms.get("llm"),
                    retrieved_chunk_ids=context.chunk_ids(),
                    outcome=checked.reason,
                )
            )
            if (
                checked.status != "refused"
                or checked.reason == "not_in_document"
                or turn.drafts >= _MAX_DRAFTS
            ):
                return checked
            rejected = checked.reason
