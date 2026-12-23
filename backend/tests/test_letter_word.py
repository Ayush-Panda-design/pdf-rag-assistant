"""A letter written in chat can be downloaded as a Word file with exactly the wording shown."""

import io
import uuid
from pathlib import Path
from urllib.parse import unquote

import pytest
from docx import Document as open_docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.drafting.letter import letter_document, letter_file_name
from app.drafting.word import LETTER, to_docx
from tests.helpers import build_app, chat, fake_llm, ready_document
from tests.test_letters import ASK, DETAILS, EXPECTED_TEXT, NEEDS, READY, always, sequence

LONG = (
    "I request two days of casual leave, on 5 and 6 January 2027, to attend a family function, "
    "and I have arranged for a colleague to take my classes on both days."
)
TEXT = (
    "The Principal,\nExample College\n\nDate: 23 December 2026\n\n"
    f"Subject: Request for casual leave: 5/6 January.\n\nSir,\n\n{LONG}\n\nYours faithfully,\nA. Example"
)


def _open(content: bytes):  # type: ignore[no-untyped-def]
    return open_docx(io.BytesIO(content))


@pytest.fixture
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


def test_every_line_is_kept_in_order_and_word_for_word() -> None:
    doc = _open(to_docx(letter_document(TEXT), LETTER))
    assert [p.text for p in doc.paragraphs] == [line for line in TEXT.split("\n") if line]


def test_the_layout_is_a_letter_not_an_affidavit() -> None:
    doc = _open(to_docx(letter_document(TEXT), LETTER))
    by_text = {p.text: p for p in doc.paragraphs}
    assert abs(doc.sections[0].left_margin - Cm(2.54)) < Cm(0.01)
    assert {r.font.size for p in doc.paragraphs for r in p.runs} == {Pt(12)}
    assert by_text[LONG].alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert by_text["The Principal,"].alignment == WD_ALIGN_PARAGRAPH.LEFT
    # A blank line in the letter is a gap; lines of one address stay together.
    assert by_text["The Principal,"].paragraph_format.space_after == Pt(0)
    assert by_text["Example College"].paragraph_format.space_after == Pt(10)
    bold = [p.text for p in doc.paragraphs if any(r.bold for r in p.runs)]
    assert bold == ["Subject: Request for casual leave: 5/6 January."]


def test_the_date_subject_and_salutation_stand_apart_without_blank_lines() -> None:
    letter = "A. Example\nCuttack\n3 March 2026\nThe Principal\nSubject: Leave\nDear Sir,\nI ask for leave."
    gaps = [p.text for p in letter_document(letter).blocks if p.space_after]  # type: ignore[union-attr]
    assert gaps == ["Cuttack", "3 March 2026", "The Principal", "Subject: Leave", "Dear Sir,"]


@pytest.mark.parametrize(
    ("letter", "name"),
    [
        (TEXT, "Letter - Request for casual leave 5 6 January.docx"),
        ("Sub: Leave", "Letter - Leave.docx"),
        ("Dear Sir,\nNo subject here.", "Letter.docx"),
        ("Subject: ../..", "Letter.docx"),
        ("Subject: " + "x" * 300, f"Letter - {'x' * 80}.docx"),
    ],
)
def test_the_file_is_named_after_the_subject(letter: str, name: str) -> None:
    assert letter_file_name(letter) == name


def test_characters_a_word_file_cannot_hold_do_not_break_the_download() -> None:
    doc = _open(
        to_docx(letter_document("Dear\x00 Sir,\x0b\n\u0b13\u0b21\u0b3c\u0b3f\u0b36\u0b3e"), LETTER)
    )
    assert [p.text for p in doc.paragraphs] == ["Dear Sir,", "\u0b13\u0b21\u0b3c\u0b3f\u0b36\u0b3e"]


@pytest.mark.usefixtures("_empty_tables")
def test_a_finished_letter_is_downloaded_from_the_chat(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(letter=always(READY), intent="letter"))
    client = TestClient(app)
    reply = chat(client, ready_document(app, tmp_path), f"{ASK}. {DETAILS}").json()
    response = client.get(f"/api/v1/chat/messages/{reply['message_id']}/letter.docx")

    assert response.status_code == 200
    assert response.headers["content-type"].endswith("wordprocessingml.document")
    assert response.headers["cache-control"] == "no-store"
    assert unquote(response.headers["content-disposition"]).endswith("Letter.docx")
    assert [p.text for p in _open(response.content).paragraphs] == EXPECTED_TEXT.split("\n")


@pytest.mark.usefixtures("_empty_tables")
def test_only_a_finished_letter_of_ones_own_can_be_downloaded(
    engine: Engine, tmp_path: Path
) -> None:
    app = build_app(tmp_path, llm=fake_llm(letter=sequence(NEEDS, READY), intent="letter"))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    asked = chat(client, document_id, ASK).json()
    ready = chat(client, document_id, DETAILS, conversation_id=asked["conversation_id"]).json()

    def status(message_id: object) -> int:
        return client.get(f"/api/v1/chat/messages/{message_id}/letter.docx").status_code

    assert status(asked["message_id"]) == 404  # the app's questions, not a letter
    assert status(uuid.uuid4()) == 404
    assert status(ready["message_id"]) == 200
    with engine.begin() as conn:
        conn.execute(text("UPDATE conversations SET owner_id = 'someone-else'"))
    assert status(ready["message_id"]) == 404
