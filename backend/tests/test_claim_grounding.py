"""PR A: answers are checked claim by claim, source ids are constrained, every call is recorded.

None of these tests says a cited passage *supports* a claim: the checks here prove only that a
kept claim points at a passage the model was actually given.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.prompt import (
    CLAIMS_DROPPED_NOTE,
    INTENT_PROMPT_VERSION,
    LETTER_PROMPT_VERSION,
    PROMPT_VERSION,
    UNCONFIRMED_TEXT,
    AnswerClaim,
    LetterModelOutput,
    LetterSegmentOutput,
)
from tests.helpers import API, build_app, chat, fake_llm, qa_output, ready_document


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, prompt_registry CASCADE"))


def fact(body: str, *ids: str) -> AnswerClaim:
    return AnswerClaim(kind="fact", text=body, citations=list(ids))


def rows(engine: Engine, sql: str) -> list[dict[str, object]]:
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(sql))]


def test_an_uncited_sentence_is_removed_even_when_another_sentence_is_cited(
    engine: Engine, tmp_path: Path
) -> None:
    """The old check accepted the whole answer if any one citation was real."""
    answer = qa_output(claims=[fact("Annual leave is 20 days.", "S1"), fact("It never expires.")])
    app = build_app(tmp_path, llm=fake_llm(lambda _m: answer))
    body = chat(TestClient(app), ready_document(app, tmp_path)).json()

    assert body["kind"] == "answer"
    assert body["answer"] == f"Annual leave is 20 days.\n\n{CLAIMS_DROPPED_NOTE}"
    assert "never expires" not in body["answer"]
    assert body["claims"] == [
        {"kind": "fact", "text": "Annual leave is 20 days.", "source_ids": ["S1"]}
    ]
    assert [c["source_id"] for c in body["citations"]] == ["S1"]
    assert body["dropped_claims"] == 1


def test_an_answer_whose_every_fact_is_uncited_is_refused(engine: Engine, tmp_path: Path) -> None:
    gap = AnswerClaim(kind="not_stated", text="The policy does not say.", citations=[])
    answer = qa_output(claims=[fact("Annual leave is 40 days."), gap])
    app = build_app(tmp_path, llm=fake_llm(lambda _m: answer))
    body = chat(TestClient(app), ready_document(app, tmp_path)).json()
    assert body["kind"] == "insufficient_context" and body["answer"] == UNCONFIRMED_TEXT


def test_claims_are_shown_again_after_a_reload(engine: Engine, tmp_path: Path) -> None:
    answer = qa_output(claims=[fact("Annual leave is 20 days.", "S1")])
    app = build_app(tmp_path, llm=fake_llm(lambda _m: answer))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    first = chat(client, document_id).json()

    history = client.get(f"{API}/chat/history", params={"document_id": document_id}).json()
    assert history["items"][-1]["response"]["claims"] == first["claims"]


def test_the_provider_is_sent_only_the_supplied_ids_as_choices(
    engine: Engine, tmp_path: Path
) -> None:
    answer = qa_output(claims=[fact("Annual leave is 20 days.", "S1")])
    llm = fake_llm(lambda _m: answer)
    app = build_app(tmp_path, llm=llm)
    chat(TestClient(app), ready_document(app, tmp_path))

    constrained = [c for c in llm.constraints if c is not None]
    assert len(constrained) == 1  # the QA call; the router has no ids to constrain
    schema = constrained[0].model_json_schema()
    ids = schema["$defs"]["AnswerClaim"]["properties"]["citations"]["items"]["enum"]
    assert ids and all(i.startswith("S") for i in ids)
    with pytest.raises(ValueError):
        constrained[0].model_validate(
            {**answer.model_dump(), "claims": [{"kind": "fact", "text": "x", "citations": ["S99"]}]}
        )


def test_every_model_call_is_recorded_with_its_prompt_and_model(
    engine: Engine, tmp_path: Path
) -> None:
    answer = qa_output(claims=[fact("Annual leave is 20 days.", "S1")])
    app = build_app(tmp_path, llm=fake_llm(lambda _m: answer))
    body = chat(TestClient(app), ready_document(app, tmp_path), "how much leave do i get").json()

    calls = rows(
        engine,
        "SELECT kind, model, prompt_version, prompt_hash, schema_hash, outcome, message_id::text,"
        " retrieved_chunk_ids, output, tokens_in FROM generations ORDER BY created_at, kind",
    )
    assert sorted(c["kind"] for c in calls) == ["intent", "qa"]
    by_kind = {c["kind"]: c for c in calls}
    assert by_kind["qa"]["prompt_version"] == PROMPT_VERSION
    assert by_kind["intent"]["prompt_version"] == INTENT_PROMPT_VERSION
    for call in calls:
        assert call["model"] == "fake-llm" and call["message_id"] == body["message_id"]
        assert len(str(call["prompt_hash"])) == 64 and len(str(call["schema_hash"])) == 64
    qa = by_kind["qa"]
    assert qa["outcome"] == "ok" and qa["retrieved_chunk_ids"]
    assert qa["output"]["claims"][0]["citations"] == ["S1"]  # type: ignore[index]

    registry = rows(engine, "SELECT prompt_version FROM prompt_registry ORDER BY 1")
    assert [r["prompt_version"] for r in registry] == sorted(
        [INTENT_PROMPT_VERSION, PROMPT_VERSION]
    )


def test_each_letter_draft_is_recorded_including_a_rejected_first_draft(
    engine: Engine, tmp_path: Path
) -> None:
    def letter(*segments: LetterSegmentOutput) -> LetterModelOutput:
        return LetterModelOutput(
            working="", status="ready", questions=[], issues=[], segments=list(segments)
        )

    uncited = letter(LetterSegmentOutput(tag="DOC", text="Leave is 20 days.", citations=[]))
    cited = letter(LetterSegmentOutput(tag="DOC", text="Leave is 20 days.", citations=["S1"]))
    drafts = [uncited, cited]
    llm = fake_llm(letter=lambda _m: drafts.pop(0), intent="letter")
    app = build_app(tmp_path, llm=llm)
    body = chat(TestClient(app), ready_document(app, tmp_path), "write a leave letter").json()
    assert body["kind"] == "letter_ready"

    letters = rows(
        engine,
        "SELECT prompt_version, outcome FROM generations WHERE kind = 'letter' ORDER BY created_at",
    )
    assert [r["prompt_version"] for r in letters] == [LETTER_PROMPT_VERSION] * 2
    assert [r["outcome"] for r in letters] == ["ungrounded_doc_segment", "ok"]
    assert [c for c in llm.constraints if c is not None][0].__name__ == "LetterModelOutput"


def test_records_are_deleted_with_the_document(engine: Engine, tmp_path: Path) -> None:
    answer = qa_output(claims=[fact("Annual leave is 20 days.", "S1")])
    app = build_app(tmp_path, llm=fake_llm(lambda _m: answer))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    chat(client, document_id)
    assert rows(engine, "SELECT count(*) AS n FROM generations")[0]["n"] == 2

    assert client.delete(f"{API}/documents/{document_id}").status_code == 204
    assert rows(engine, "SELECT count(*) AS n FROM generations")[0]["n"] == 0
