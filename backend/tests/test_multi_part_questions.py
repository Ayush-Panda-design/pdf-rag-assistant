"""Regression: a five-part question was refused outright because some parts were not in the PDF.

The uploaded Northstar policy lists "6. Appeals and student support" in its contents page, but its
pages jump from 5.5 to section 8, so only the appeal deadline (a worked example) is stated. The
right reply gives the deadline and says the rest is not stated. With section 6 present, every part
must reach the model. The scripted model below can only use the text it is sent.
"""

from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.llm.base import LLMMessage
from app.prompt import REFUSAL_TEXT, AnswerClaim, QAModelOutput, QuestionPart
from tests.conftest import make_settings
from tests.helpers import build_app, chat, count, fake_llm, qa_calls, qa_output, ready_document
from tests.test_chat_quality import sources_in

QUESTION = """\
I received an attendance adjustment rejection from the Academic Affairs Office. I believe the \
decision was incorrect because my medical absence documents were submitted within the prescribed \
deadline.
Explain the appeal process available to me.
Include:

1. Authority to whom I should appeal.
2. Submission deadline.
3. Required documents.
4. Who will review the appeal.
5. Expected decision timeline."""

# What the document must literally say for each part to count as answered.
FACTS = {
    "authority": "first-level appeal to the Academic Affairs Office",
    "deadline": "5 working days after the decision is communicated",
    "documents": "academic appeal form, a copy of the challenged decision",
    "reviewer": "Appeals Panel reviews the appeal",
    "timeline": "written decision within 10 working days",
}

CONTENTS = [
    "Contents",
    "4 Leave and medical absence. 5 Assessment, revaluation and deadlines. 6 Appeals and student "
    "support. 8 Worked examples and policy limits.",
    "1.1 Purpose. This policy covers recording attendance, examination eligibility, documented "
    "leave, revaluation and submitting academic appeals at Northstar Institute.",
]
ATTENDANCE = [
    "2. Attendance requirements",
    "2.1 Minimum attendance. A student must attend at least 75% of eligible sessions in each "
    "course to qualify for the end-semester examination in that course.",
    "2.3 Publication. Course coordinators must update attendance records at least once every 14 "
    "calendar days. Students should report an error within 5 working days after the update.",
]
MEDICAL = [
    "4. Leave and medical absence",
    "4.2 Medical documentation. The student must submit the medical absence form and a "
    "certificate within 5 working days after returning to classes.",
    "4.4 Approval authority. The Academic Affairs Office makes the final attendance adjustment "
    "decision within 7 working days after receiving a complete application.",
    "4.5 Late applications. The Academic Affairs Office must record its reasons for accepting or "
    "rejecting a late application.",
]
REVALUATION = [
    "5. Assessment, revaluation and deadlines",
    "5.3 Revaluation deadline. The revaluation request must be submitted within 7 calendar days "
    "after the official result publication date.",
    "5.5 Outcome. The revaluation outcome is normally published within 15 working days after the "
    "application deadline.",
]
APPEALS = [
    "6. Appeals and student support",
    "6.1 First-level appeal. A student may submit a first-level appeal to the Academic Affairs "
    "Office within 5 working days after the decision is communicated. The student must attach the "
    "academic appeal form, a copy of the challenged decision and relevant supporting documents.",
    "6.2 Review. The Appeals Panel reviews the appeal. The office acknowledges a complete appeal "
    "within 2 working days. The panel should issue a reasoned written decision within 10 working "
    "days after receiving the complete appeal.",
]
EXAMPLES = [
    "8. Worked examples and policy limits",
    "Example C. A student receives a result on 4 December and must submit the revaluation request "
    "within 7 calendar days after official publication.",
    "Example D. A student receives an attendance adjustment rejection on a Tuesday. The student "
    "has 5 working days after the decision is communicated to submit an appeal.",
    "8.1 Matters not specified. This policy does not specify tuition refunds or scholarships.",
]
AS_UPLOADED = [CONTENTS, ATTENDANCE, MEDICAL, REVALUATION, EXAMPLES]
COMPLETE = [CONTENTS, ATTENDANCE, MEDICAL, REVALUATION, APPEALS, EXAMPLES]

# Small enough that the document has more chunks than top_k, so retrieval has to choose.
SMALL_CHUNKS: dict[str, object] = {
    "chunk_size_chars": 320,
    "chunk_overlap_chars": 40,
    "retrieval_top_k": 6,
}


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


def literal_model(messages: Sequence[LLMMessage]) -> QAModelOutput:
    """Reports a fact only if a source it was sent states it word for word."""
    sources = [(sid, " ".join(body.split())) for sid, body in sources_in(messages)]
    found = {
        part: next((sid for sid, body in sources if fact in body), "")
        for part, fact in FACTS.items()
    }
    claims = [
        AnswerClaim(kind="fact", text=FACTS[p], citations=[sid])
        if sid
        else AnswerClaim(
            kind="not_stated", text=f"{p}: the document does not state it", citations=[]
        )
        for p, sid in found.items()
    ]
    supported = any(found.values())
    return qa_output(
        parts=[QuestionPart(asked=p, source=sid) for p, sid in found.items()],
        answerable=supported,
        claims=claims if supported else [],
    )


def test_the_parts_are_checked_before_the_model_decides_to_refuse() -> None:
    """Models fill fields in order. Deciding "answerable" first is what caused the refusal."""
    fields = list(QAModelOutput.model_json_schema()["properties"])
    assert fields.index("parts") < fields.index("working")
    assert fields.index("working") < fields.index("answerable") < fields.index("claims")


def test_the_part_the_pdf_states_is_answered_and_the_rest_is_reported_missing(
    engine: Engine, tmp_path: Path
) -> None:
    app = build_app(tmp_path, llm=fake_llm(literal_model), **SMALL_CHUNKS)
    document_id = ready_document(app, tmp_path, AS_UPLOADED)
    body = chat(TestClient(app), document_id, QUESTION).json()

    assert body["kind"] == "answer"
    assert FACTS["deadline"] in body["answer"]
    for part in ("authority", "documents", "reviewer", "timeline"):
        assert f"{part}: the document does not state it" in body["answer"]
    [citation] = body["citations"]
    assert citation["page_start"] <= len(AS_UPLOADED) <= citation["page_end"]


def test_every_part_reaches_the_model_when_the_pdf_has_the_appeals_section(
    engine: Engine, tmp_path: Path
) -> None:
    app = build_app(tmp_path, llm=fake_llm(literal_model), **SMALL_CHUNKS)
    document_id = ready_document(app, tmp_path, COMPLETE)
    assert count(engine, "chunks") > app.state.settings.retrieval_top_k
    body = chat(TestClient(app), document_id, QUESTION).json()

    assert body["kind"] == "answer"
    assert all(fact in body["answer"] for fact in FACTS.values())
    page = COMPLETE.index(APPEALS) + 1
    assert any(c["page_start"] <= page <= c["page_end"] for c in body["citations"])


def test_a_missing_section_is_never_borrowed_from_another_document(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(literal_model)
    app = build_app(tmp_path, llm=llm, **SMALL_CHUNKS)
    ready_document(app, tmp_path, COMPLETE)
    document_id = ready_document(app, tmp_path, AS_UPLOADED)
    body = chat(TestClient(app), document_id, QUESTION).json()

    sent = " ".join(" ".join(b.split()) for _, b in sources_in(qa_calls(llm)[0]))
    assert FACTS["deadline"] in sent
    assert "Appeals Panel" not in sent and "Appeals Panel" not in body["answer"]


def test_a_question_with_no_supported_part_is_still_refused(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(literal_model), **SMALL_CHUNKS)
    document_id = ready_document(app, tmp_path, [ATTENDANCE, REVALUATION])
    body = chat(TestClient(app), document_id, QUESTION).json()

    assert body["kind"] == "insufficient_context"
    assert body["answer"] == REFUSAL_TEXT and body["citations"] == []
