"""Neighbour expansion, query rewriting, clarifying questions and letter spacing. No database."""

from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import BaseModel

from app.llm.base import LLMMessage
from app.llm.fake import FakeLLM
from app.prompt import (
    QA_CLARIFY_RULE,
    QA_NO_CLARIFY_RULE,
    IntentOutput,
    QAModelOutput,
    TranscriptTurn,
    build_intent_messages,
    build_qa_messages,
)
from app.rag.clarify import check_clarification
from app.rag.context import build_context, build_expanded_context, neighbour_indices
from app.rag.letters import GroundedSegment, needs_space, render_letter
from app.rag.ports import RetrievedChunk
from app.services.grounding import ContextProvider
from app.services.intent import IntentClassifier
from app.services.qa import QAResponder
from app.services.transcript import HistoryItem, last_was_clarification, recent_turns
from tests.helpers import qa_output


def chunk(index: int | None, text: str = "text", *, score: float = 0.5, sim: float = 0.8):
    return RetrievedChunk(
        chunk_id=f"c{index}",
        document_id="00000000-0000-0000-0000-000000000000",
        page_start=1,
        page_end=1,
        section=None,
        raw_text=text,
        score=score,
        similarity=sim,
        chunk_index=index,
    )


# --- which neighbours to fetch ----------------------------------------------------------------


def test_neighbours_surround_only_the_top_hits_and_skip_known_chunks() -> None:
    hits = [chunk(10), chunk(30), chunk(11), chunk(50)]
    # top 2 hits (10 and 30), window 1; 11 is already a hit so it is not fetched again
    assert neighbour_indices(hits, expand_top=2, window=1) == [9, 29, 31]


def test_neighbours_respect_window_and_never_go_below_zero() -> None:
    assert neighbour_indices([chunk(1)], expand_top=1, window=2) == [0, 2, 3]
    assert neighbour_indices([chunk(0)], expand_top=1, window=1) == [1]


@pytest.mark.parametrize(("expand_top", "window"), [(0, 1), (3, 0)])
def test_expansion_can_be_switched_off(expand_top: int, window: int) -> None:
    assert neighbour_indices([chunk(5)], expand_top=expand_top, window=window) == []


def test_chunks_without_a_position_are_ignored() -> None:
    assert neighbour_indices([chunk(None)], expand_top=1, window=1) == []


# --- packing the expanded context -------------------------------------------------------------


def test_expanded_context_is_in_document_order_with_fresh_source_ids() -> None:
    hits = [chunk(12, "module 3"), chunk(10, "module 1")]
    neighbours = [chunk(11, "module 2", score=0.0), chunk(13, "module 4", score=0.0)]
    items = build_expanded_context(hits, neighbours, max_tokens=10_000)
    assert [i.source_id for i in items] == ["S1", "S2", "S3", "S4"]
    assert [i.chunk.raw_text for i in items] == ["module 1", "module 2", "module 3", "module 4"]


def test_hits_keep_their_place_in_the_budget_before_neighbours() -> None:
    big = "x" * 400  # ~100 tokens plus overhead
    hits = [chunk(5, big)]
    neighbours = [chunk(4, big, score=0.0), chunk(6, big, score=0.0)]
    # room for the hit and exactly one neighbour
    items = build_expanded_context(hits, neighbours, max_tokens=2 * (100 + 24) + 5)
    texts = {i.chunk.chunk_id for i in items}
    assert "c5" in texts and len(items) == 2


def test_plain_context_is_unchanged_and_ranked() -> None:
    items = build_context([chunk(9, "a"), chunk(2, "b")], max_tokens=1000)
    assert [i.chunk.chunk_id for i in items] == ["c9", "c2"]
    assert [i.source_id for i in items] == ["S1", "S2"]


class FakeRetriever:
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.chunks = chunks

    def retrieve(self, **_: Any) -> list[RetrievedChunk]:
        return self.chunks


class FakeNeighbours:
    def __init__(self, store: dict[int, RetrievedChunk]) -> None:
        self.store = store
        self.requested: list[int] = []

    def fetch_by_index(self, *, indices: Sequence[int], **_: Any) -> list[RetrievedChunk]:
        self.requested = list(indices)
        return [self.store[i] for i in indices if i in self.store]


def provider(
    chunks: list[RetrievedChunk],
    neighbours: FakeNeighbours | None,
    *,
    min_similarity: float | None = None,
) -> ContextProvider:
    return ContextProvider(
        retriever=FakeRetriever(chunks),
        top_k=6,
        min_similarity=min_similarity,
        context_max_tokens=10_000,
        neighbours=neighbours,
        expand_top=3,
        neighbour_window=1,
    )


def test_provider_adds_the_text_around_a_hit() -> None:
    store = {i: chunk(i, f"part {i}", score=0.0) for i in range(8, 13)}
    neighbours = FakeNeighbours(store)
    context = provider([chunk(10, "part 10")], neighbours).fetch(
        query="q", owner_id="o", document_id="00000000-0000-0000-0000-000000000000"
    )
    assert neighbours.requested == [9, 11]
    assert [i.chunk.raw_text for i in context.items] == ["part 9", "part 10", "part 11"]
    assert context.retrieved == 1 and context.expanded == 2


def test_provider_does_not_touch_neighbours_when_the_gate_closes() -> None:
    neighbours = FakeNeighbours({})
    context = provider([chunk(10, sim=0.2)], neighbours, min_similarity=0.5).fetch(
        query="q", owner_id="o", document_id="d"
    )
    assert context.skip == "below_similarity_floor"
    assert neighbours.requested == []


def test_provider_works_without_a_neighbour_reader() -> None:
    context = provider([chunk(10, "only")], None).fetch(query="q", owner_id="o", document_id="d")
    assert [i.chunk.raw_text for i in context.items] == ["only"] and context.expanded == 0


# --- clarifying questions ---------------------------------------------------------------------


def test_a_good_clarification_is_accepted_and_cleaned() -> None:
    result = check_clarification(
        answerable=False,
        question="  Which one do you mean? ",
        options=[" Machine Learning ", "Machine  Learning Lab", "machine learning"],
    )
    assert result is not None
    assert result.question == "Which one do you mean?"
    assert result.options == ["Machine Learning", "Machine Learning Lab"]  # trimmed, de-duplicated


@pytest.mark.parametrize(
    ("answerable", "question", "options"),
    [
        (True, "Which one?", ["A", "B"]),  # it answered, so there is nothing to ask
        (False, "   ", ["A", "B"]),
        (False, "Q" * 201, ["A", "B"]),
        (False, "Which?", ["Only one"]),
        (False, "Which?", ["A", "a", " A "]),  # duplicates collapse to one option
        (False, "Which?", ["A", "B" * 81]),
    ],
)
def test_a_malformed_clarification_is_ignored(
    answerable: bool, question: str, options: list[str]
) -> None:
    assert check_clarification(answerable=answerable, question=question, options=options) is None


def out(**fields: Any) -> QAModelOutput:
    base: dict[str, Any] = {
        "parts": [],
        "working": "",
        "answerable": False,
        "answer": "",
        "citations": [],
        "clarification": "",
        "options": [],
    }
    return qa_output(**{**base, **fields})


ASK = out(clarification="Which subject do you mean?", options=["Operating Systems", "Networks"])


def qa(reply: BaseModel, retriever_chunks: list[RetrievedChunk] | None = None) -> QAResponder:
    llm = FakeLLM(lambda _messages: reply)
    return QAResponder(
        provider=provider(retriever_chunks or [chunk(1, "some text")], None),
        llm=llm,
        temperature=0.0,
    )


def test_the_model_can_ask_instead_of_answering() -> None:
    turn = qa(ASK).answer(question="ml?", owner_id="o", document_id="d")
    assert turn.kind == "clarification"
    assert turn.text == "Which subject do you mean?"
    assert turn.options == ["Operating Systems", "Networks"]
    assert turn.citations == []


def test_asking_is_not_allowed_twice_in_a_row() -> None:
    turn = qa(ASK).answer(question="ml?", owner_id="o", document_id="d", allow_clarification=False)
    assert turn.kind == "insufficient_context"
    assert turn.options == []


def test_an_answer_wins_over_a_clarification_that_came_with_it() -> None:
    both = out(
        answerable=True,
        answer="Twenty days.",
        citations=["S1"],
        clarification="Which?",
        options=["A", "B"],
    )
    turn = qa(both).answer(question="leave?", owner_id="o", document_id="d")
    assert turn.kind == "answer" and turn.options == []


def test_a_malformed_ask_becomes_a_plain_refusal() -> None:
    bad = out(clarification="Which?", options=["Only one"])
    assert qa(bad).answer(question="x", owner_id="o", document_id="d").kind == (
        "insufficient_context"
    )


def test_the_prompt_only_offers_asking_when_it_is_allowed() -> None:
    allowed = build_qa_messages("q", [], allow_clarification=True)[0].content
    refused = build_qa_messages("q", [], allow_clarification=False)[0].content
    assert QA_CLARIFY_RULE in allowed and QA_NO_CLARIFY_RULE not in allowed
    assert QA_NO_CLARIFY_RULE in refused and QA_CLARIFY_RULE not in refused


# --- rewriting the question -------------------------------------------------------------------


def classify(reply: IntentOutput, **kwargs: Any) -> tuple[Any, list[Sequence[LLMMessage]]]:
    llm = FakeLLM(lambda _messages: reply)
    result = IntentClassifier(llm=llm).classify("os", pending_letter=False, **kwargs)
    return result, llm.calls


def test_the_rewrite_is_used_as_the_standalone_question() -> None:
    result, _ = classify(
        IntentOutput(intent="question", standalone_question="What is the syllabus of OS?  ")
    )
    assert result.standalone_question == "What is the syllabus of OS?"


@pytest.mark.parametrize("bad", ["", "   ", "x" * 401])
def test_an_unusable_rewrite_falls_back_to_the_users_words(bad: str) -> None:
    result, _ = classify(IntentOutput(intent="question", standalone_question=bad))
    assert result.standalone_question == "os"


def test_recent_turns_reach_the_rewrite_prompt() -> None:
    recent = [
        TranscriptTurn(role="user", content="ml?"),
        TranscriptTurn(role="assistant", content="Which subject do you mean?"),
    ]
    _, calls = classify(IntentOutput(intent="question", standalone_question="x"), recent=recent)
    user = next(m.content for m in calls[0] if m.role == "user")
    assert user.index("User: ml?") < user.index("Assistant: Which subject do you mean?")
    assert user.endswith("Latest message: os")


def test_no_history_block_when_there_is_none() -> None:
    user = build_intent_messages("hi", pending_letter=False)[1].content
    assert "Recent conversation" not in user


def test_long_history_is_truncated_in_the_prompt() -> None:
    recent = [TranscriptTurn(role="assistant", content="y" * 5000)]
    user = build_intent_messages("hi", pending_letter=False, recent=recent)[1].content
    assert len(user) < 1000


def history(*items: tuple[str, str | None, str]) -> list[HistoryItem]:
    return [HistoryItem(role=r, kind=k, content=c) for r, k, c in items]


def test_only_the_last_few_messages_are_kept() -> None:
    items = history(*[("user", None, str(n)) for n in range(10)])
    assert [t.content for t in recent_turns(items, limit=3)] == ["7", "8", "9"]


def test_it_knows_when_the_last_reply_was_a_clarification() -> None:
    asked = history(("user", None, "ml"), ("assistant", "clarification", "Which?"))
    assert last_was_clarification(asked)
    assert not last_was_clarification(asked + history(("user", None, "OS")))
    assert not last_was_clarification([])


# --- letter spacing ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("previous", "following", "expected"),
    [
        ("semester", ".", False),
        ("semester", ", and more", False),
        ("Dear Sir,\n", "Text", False),
        ("Text", "\nRegards", False),
        ("Text ", "more", False),
        ("(", "note", False),
        ("Text", "(note)", True),
        ("First part.", "Second part", True),
        ("100", "%", False),
    ],
)
def test_segments_join_without_a_stray_space(previous: str, following: str, expected: bool) -> None:
    assert needs_space(previous, following) is expected


def test_a_letter_renders_without_a_space_before_punctuation() -> None:
    segments: Sequence[GroundedSegment] = [
        GroundedSegment("FORMAL", "Dear Sir,\n"),
        GroundedSegment("DOC", "I request the 5th semester"),
        GroundedSegment("FORMAL", "."),
        GroundedSegment("DOC", "The course covers parsing"),
        GroundedSegment("FORMAL", ","),
        GroundedSegment("USER", "as I wrote."),
    ]
    assert render_letter(segments) == (
        "Dear Sir,\nI request the 5th semester. The course covers parsing, as I wrote."
    )


def test_five_real_choices_are_offered_and_a_very_long_list_is_cut_not_refused() -> None:
    """Regression: a PDF with five labs produced a good question that was thrown away."""
    labs = [f"Lab {n}" for n in range(1, 6)]
    five = check_clarification(answerable=False, question="Which lab?", options=labs)
    assert five is not None and five.options == labs

    many = check_clarification(
        answerable=False, question="Which?", options=[f"Option {n}" for n in range(20)]
    )
    assert many is not None and len(many.options) == 6
