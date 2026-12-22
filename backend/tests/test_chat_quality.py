"""Neighbour chunks from the real database, and the clarify-then-answer chat flow."""

import re
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.llm.base import LLMMessage
from app.prompt import QA_CLARIFY_RULE, QA_NO_CLARIFY_RULE, QAModelOutput
from tests.helpers import (
    build_app,
    chat,
    fake_llm,
    intent_calls,
    qa_calls,
    qa_output,
    ready_document,
    system_of,
)

SOURCE_BLOCK = re.compile(r'<source id="(S\d+)"[^>]*>\n(.*?)\n</source>', re.DOTALL)

# One paragraph per module, each with a marker word only it contains.
MODULES = [
    [f"Module {n}. Topic{n} covers marker{n} concepts and exercises for the course unit." * 2]
    for n in range(1, 8)
]


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


def reply(**fields: object) -> QAModelOutput:
    base: dict[str, object] = {
        "parts": [],
        "working": "",
        "answerable": True,
        "answer": "x",
        "citations": ["S1"],
        "clarification": "",
        "options": [],
    }
    return qa_output(**{**base, **fields})  # type: ignore[arg-type]


def answers(output: QAModelOutput) -> Callable[[Sequence[LLMMessage]], BaseModel]:
    return lambda _messages: output


def sources_in(messages: Sequence[LLMMessage]) -> list[tuple[str, str]]:
    user = next(m.content for m in messages if m.role == "user")
    return SOURCE_BLOCK.findall(user)


def small_chunks(**extra: object) -> dict[str, object]:
    return {"chunk_size_chars": 200, "chunk_overlap_chars": 20, "retrieval_top_k": 1, **extra}


# --- neighbours -------------------------------------------------------------------------------


def test_the_text_around_the_best_hit_is_added_in_document_order(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(answers(reply()))
    app = build_app(tmp_path, llm=llm, **small_chunks())
    document_id = ready_document(app, tmp_path, MODULES)
    chat(TestClient(app), document_id, "marker4")

    blocks = sources_in(qa_calls(llm)[0])
    assert len(blocks) >= 3, "expected the hit plus its neighbours"
    assert [sid for sid, _ in blocks] == [f"S{n}" for n in range(1, len(blocks) + 1)]
    numbers = [int(m) for _, body in blocks for m in re.findall(r"marker(\d)", body)]
    assert numbers == sorted(numbers) and 4 in numbers  # document order, best hit included
    assert 3 in numbers or 5 in numbers  # something beyond the hit itself


def test_expansion_can_be_switched_off(engine: Engine, tmp_path: Path) -> None:
    llm = fake_llm(answers(reply()))
    app = build_app(tmp_path, llm=llm, **small_chunks(retrieval_expand_top=0))
    chat(TestClient(app), ready_document(app, tmp_path, MODULES), "marker4")
    assert len(sources_in(qa_calls(llm)[0])) == 1


def test_citations_for_added_neighbours_are_real_chunks_of_the_document(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(answers(reply(citations=["S1", "S2", "S3"])))
    app = build_app(tmp_path, llm=llm, **small_chunks())
    document_id = ready_document(app, tmp_path, MODULES)
    body = chat(TestClient(app), document_id, "marker4").json()

    assert body["kind"] == "answer"
    with engine.connect() as conn:
        known = {str(r.id) for r in conn.execute(text("SELECT id FROM chunks"))}
    assert body["citations"] and {c["chunk_id"] for c in body["citations"]} <= known


# --- clarify, then answer ---------------------------------------------------------------------

ASK = reply(
    answerable=False,
    answer="",
    citations=[],
    clarification="Which subject do you mean?",
    options=["Operating Systems", "Machine Learning"],
)


def clarify_then_answer() -> Callable[[Sequence[LLMMessage]], BaseModel]:
    """Asks the first time; answers once asking is no longer allowed."""

    def handler(messages: Sequence[LLMMessage]) -> BaseModel:
        return ASK if QA_CLARIFY_RULE in system_of(messages) else reply(answer="Five modules.")

    return handler


def rewrite(latest: str) -> str:
    return (
        "What is the syllabus of Operating Systems (OS)?"
        if latest == "Operating Systems"
        else latest
    )


def test_an_ambiguous_question_gets_options_and_the_choice_gets_an_answer(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(clarify_then_answer(), standalone=rewrite)
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    first = chat(client, document_id, "ml").json()
    assert first["kind"] == "clarification"
    assert first["answer"] == "Which subject do you mean?"
    assert first["options"] == ["Operating Systems", "Machine Learning"]
    assert first["citations"] == [] and first["interpreted_as"] is None

    second = chat(
        client, document_id, "Operating Systems", conversation_id=first["conversation_id"]
    )
    body = second.json()
    assert body["kind"] == "answer" and body["answer"] == "Five modules."
    assert body["interpreted_as"] == "What is the syllabus of Operating Systems (OS)?"
    assert body["options"] == []

    # The rewrite step saw the question and our clarification, so the bare reply made sense.
    recent = next(m.content for m in intent_calls(llm)[1] if m.role == "user")
    assert "User: ml" in recent and "Assistant: Which subject do you mean?" in recent
    # The answer step searched on, and was asked, the standalone question; and may not ask again.
    qa_messages = qa_calls(llm)[1]
    assert "Question: What is the syllabus of Operating Systems (OS)?" in qa_messages[1].content
    assert QA_NO_CLARIFY_RULE in system_of(qa_messages)


def test_a_clarification_is_saved_without_an_answerable_flag(
    engine: Engine, tmp_path: Path
) -> None:
    app = build_app(tmp_path, llm=fake_llm(answers(ASK)))
    chat(TestClient(app), ready_document(app, tmp_path), "ml")
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT kind, answerable, content FROM messages WHERE role = 'assistant'")
        ).one()
    assert (row.kind, row.answerable, row.content) == (
        "clarification",
        None,
        "Which subject do you mean?",
    )


def test_a_model_that_keeps_asking_is_cut_off_after_one_question(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(answers(ASK))  # asks every time, whatever the prompt says
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    first = chat(client, document_id, "ml").json()
    second = chat(client, document_id, "Machine Learning", conversation_id=first["conversation_id"])
    assert first["kind"] == "clarification"
    assert second.json()["kind"] == "insufficient_context"


def test_the_users_own_wording_reaches_the_model_when_it_was_rewritten(
    engine: Engine, tmp_path: Path
) -> None:
    """Regression: "lab timings" was rewritten to one lab, and the other two were never considered."""
    llm = fake_llm(answers(reply()), standalone=lambda _m: "When is the Programming Lab open?")
    app = build_app(tmp_path, llm=llm)
    chat(TestClient(app), ready_document(app, tmp_path), "lab timings")
    assert "The user typed: lab timings" in qa_calls(llm)[0][-1].content

    unchanged = fake_llm(answers(reply()))
    app = build_app(tmp_path / "b", llm=unchanged)
    chat(TestClient(app), ready_document(app, tmp_path), "How many days of leave?")
    assert "The user typed" not in qa_calls(unchanged)[0][-1].content


def test_an_unchanged_question_is_not_reported_as_rephrased(engine: Engine, tmp_path: Path) -> None:
    llm = fake_llm(answers(reply()), standalone=lambda latest: latest.upper() + "?")
    app = build_app(tmp_path, llm=llm)
    body = chat(TestClient(app), ready_document(app, tmp_path), "how many days of leave").json()
    assert body["kind"] == "answer" and body["interpreted_as"] is None
