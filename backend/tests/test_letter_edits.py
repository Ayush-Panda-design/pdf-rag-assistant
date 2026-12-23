"""An officer changes a finished letter on the screen: the saved letter, the Word file and later
requests use the new words, no model is asked, and nothing typed by hand is shown as if it came
from the document."""

import io
import uuid
from pathlib import Path

import pytest
from docx import Document as open_docx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.llm.fake import FakeLLM
from app.rag.letters import needs_space
from app.schemas.chat import CitationView, LetterSegmentView
from app.services.letter_edits import mark_changes, own_words
from app.services.transcript import LETTER_EDIT, HistoryItem, letter_transcript
from tests.helpers import API, build_app, chat, count, fake_llm, letter_calls, ready_document
from tests.test_letters import (
    ASK,
    DETAILS,
    EXPECTED_TEXT,
    NEEDS,
    READY,
    letter,
    seg,
    sequence,
    user_prompt,
)

RULE = "Leave requests must be made two weeks ahead."

# --- which parts are still as drafted ---------------------------------------------------------

PAGE = CitationView(
    source_id="S1", chunk_id="c1", page_start=4, page_end=4, section=None, excerpt=RULE
)


def part(tag: str, words: str) -> LetterSegmentView:
    return LetterSegmentView(
        tag=tag,  # type: ignore[arg-type]
        text=words,
        citations=[PAGE] if tag == "DOC" else [],
    )


DRAFTED = [
    part("FORMAL", "Dear Sir,\n"),
    part("DOC", RULE),
    part("USER", "I am Asha"),
    part("FORMAL", "."),
    part("DOC", "\nLeave is paid."),
    part("FORMAL", "\nYours faithfully,"),
]
WHOLE = "Dear Sir,\nLeave requests must be made two weeks ahead. I am Asha.\nLeave is paid.\nYours faithfully,"


def marks(new: str) -> list[tuple[str, str]]:
    segments = mark_changes(new, DRAFTED)
    assert "".join(s.text for s in segments) == new  # not a character is lost or moved
    # The page and the server put a space between parts that need one: none may be added here.
    for before, after in zip(segments, segments[1:], strict=False):
        assert not needs_space(before.text, after.text)
    assert all(bool(s.citations) == (s.tag == "DOC") for s in segments)
    return [(s.tag, s.text.strip()) for s in segments]


def test_untouched_parts_keep_their_marks() -> None:
    assert marks(WHOLE + "\nAsha") == [
        ("FORMAL", "Dear Sir,"),
        ("DOC", RULE),
        ("USER", "I am Asha"),
        ("FORMAL", "."),
        ("DOC", "Leave is paid."),
        ("FORMAL", "Yours faithfully,"),
        ("USER", "Asha"),
    ]


@pytest.mark.parametrize(
    "changed",
    [
        "Leave requests must be made three weeks ahead.",
        "Leave requests must not be made two weeks ahead.",
        "Leave requests must be made ahead.",  # words taken out leave nothing typed to see
        "Leave requests must be made two weeks ahead!",
    ],
)
def test_a_changed_statement_is_no_longer_shown_as_the_document_s(changed: str) -> None:
    found = marks(WHOLE.replace(RULE, changed))
    assert ("USER", f"{changed} I am Asha") in found
    assert ("DOC", "Leave is paid.") in found  # the other statement still is


def test_a_line_added_to_standard_wording_leaves_the_lines_around_it_as_they_were() -> None:
    closing = "I request early orders.\n\nYours faithfully,\n"
    segments = mark_changes(
        closing.replace("Yours", "My papers are enclosed.\n\nYours"), [part("FORMAL", closing)]
    )
    assert [(s.tag, s.text.strip()) for s in segments] == [
        ("FORMAL", "I request early orders."),
        ("USER", "My papers are enclosed."),
        ("FORMAL", "Yours faithfully,"),
    ]
    # The same in a statement of the document changes what it says.
    rule = "Leave is paid\nfor ten days."
    changed = mark_changes("Leave is paid\nin part\nfor ten days.", [part("DOC", rule)])
    assert [s.tag for s in changed] == ["USER"]
    assert [s.tag for s in mark_changes("Leave is paid", [part("DOC", rule)])] == ["USER"]


def test_line_breaks_and_spaces_are_not_a_change_of_wording() -> None:
    spaced = WHOLE.replace("made two", "made\n\ntwo").replace(" I am", "\n\n   I am")
    assert ("DOC", RULE.replace("made two", "made\n\ntwo")) in marks(spaced)


def test_a_part_taken_out_is_gone_and_a_part_typed_against_another_joins_it() -> None:
    assert [m for m in marks(WHOLE.replace(RULE + " ", "")) if m[0] == "DOC"] == [
        ("DOC", "Leave is paid.")
    ]
    # "(see note)" is written against the statement, so the two are read as one.
    glued = marks(WHOLE.replace("Leave is paid.", "Leave is paid./unpaid"))
    assert not any(tag == "DOC" and "paid" in words for tag, words in glued)


@pytest.mark.parametrize(
    "new",
    ["...", "x", "Dear Sir,\n" * 3, WHOLE[::-1], WHOLE * 2, "\u0b13\u0b21\u0b3c\u0b3f\u0b36\u0b3e"],
)
def test_any_text_can_be_marked(new: str) -> None:
    assert marks(new)


def test_a_long_letter_is_marked_quickly() -> None:
    long = [part("DOC", f"The rule number {i} is stated on this page.") for i in range(400)]
    segments = mark_changes(" ".join(s.text for s in long[1:]) + " End.", long)
    assert sum(s.tag == "DOC" for s in segments) == 399


def test_later_changes_in_the_chat_are_told_what_was_typed_by_hand() -> None:
    history = [
        HistoryItem("user", None, "A letter please"),
        HistoryItem("assistant", "letter_ready", "Dear Sir, from 9 March.", typed="from 9 March."),
        HistoryItem("user", LETTER_EDIT, "Shorter"),
        HistoryItem("assistant", "letter_ready", "Sir, from 9 March."),
    ]
    turns = letter_transcript(history, "More polite", editing=True)
    assert [t.role for t in turns] == ["user", "assistant", "user", "user", "assistant", "user"]
    assert turns[2].content.endswith("in my own words:\nfrom 9 March.")
    assert own_words([part("DOC", "A."), part("USER", " b \n")]) == "b"


# --- through the API --------------------------------------------------------------------------

NEW_TEXT = EXPECTED_TEXT.replace("7 March", "9 March")


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


# The letter as the model writes it again after the officer's correction.
SHORTER = letter(
    "ready",
    segments=[seg("DOC", RULE, "S1"), seg("USER", "I am Asha and I request leave until 9 March.")],
)


@pytest.fixture
def llm() -> FakeLLM:
    intents = iter(["letter", "letter_edit"])
    return fake_llm(letter=sequence(READY, SHORTER), intent=lambda _messages: next(intents))


@pytest.fixture
def app(engine: Engine, tmp_path: Path, llm: FakeLLM) -> FastAPI:
    return build_app(tmp_path, llm=llm)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def document_id(app: FastAPI, tmp_path: Path) -> str:
    return ready_document(app, tmp_path)


@pytest.fixture
def ready(client: TestClient, document_id: str) -> dict:  # type: ignore[type-arg]
    reply = chat(client, document_id, f"{ASK}. {DETAILS}").json()
    assert reply["kind"] == "letter_ready"
    assert (reply["letter_revision"], reply["letter_original"]) == (0, None)
    return reply  # type: ignore[no-any-return]


def save(client: TestClient, message_id: object, new: str, revision: int = 0):  # type: ignore[no-untyped-def]
    return client.patch(
        f"{API}/chat/messages/{message_id}/letter", json={"revision": revision, "text": new}
    )


def test_a_saved_change_is_in_the_chat_and_in_the_word_file(
    client: TestClient,
    document_id: str,
    ready: dict,
    llm: FakeLLM,
    engine: Engine,  # type: ignore[type-arg]
) -> None:
    asked, charged = len(llm.calls), count(engine, "rate_events")
    saved = save(client, ready["message_id"], NEW_TEXT)
    assert saved.status_code == 200
    body = saved.json()
    assert body["answer"] == NEW_TEXT
    assert (body["letter_revision"], body["letter_original"]) == (1, EXPECTED_TEXT)
    assert [s["text"].strip() for s in body["letter"] if s["tag"] == "DOC"] == [RULE]
    assert body["citations"] == ready["citations"]
    assert body["message_id"] == ready["message_id"]
    # It costs neither an AI call nor one of the day's messages.
    assert (len(llm.calls), count(engine, "rate_events")) == (asked, charged)

    again = client.get(f"{API}/chat/history", params={"document_id": document_id}).json()
    assert again["items"][-1]["response"] == body
    word = client.get(f"{API}/chat/messages/{ready['message_id']}/letter.docx")
    lines = [p.text for p in open_docx(io.BytesIO(word.content)).paragraphs]
    assert lines == NEW_TEXT.split("\n")


def test_a_statement_the_officer_rewrites_loses_its_source(client: TestClient, ready: dict) -> None:  # type: ignore[type-arg]
    body = save(client, ready["message_id"], EXPECTED_TEXT.replace("two weeks", "one week")).json()
    assert not any(s["tag"] == "DOC" for s in body["letter"])
    assert body["citations"] == []
    # Typing the old words back also brings back the page.
    back = save(client, ready["message_id"], EXPECTED_TEXT, revision=1).json()
    assert back["letter"] == ready["letter"]
    assert back["citations"] == ready["citations"]
    assert (back["letter_revision"], back["letter_original"]) == (2, None)


def test_a_fact_typed_by_hand_survives_a_change_asked_for_in_the_chat(
    client: TestClient,
    document_id: str,
    ready: dict,
    llm: FakeLLM,  # type: ignore[type-arg]
) -> None:
    """9 March was never said in the chat: without the typed words the new letter would be refused
    as having an invented date."""
    save(client, ready["message_id"], NEW_TEXT)
    reply = chat(
        client, document_id, "Make it shorter", conversation_id=ready["conversation_id"]
    ).json()
    assert reply["kind"] == "letter_ready"
    assert "until 9 March" in reply["answer"]
    prompt = user_prompt(letter_calls(llm)[-1])
    assert NEW_TEXT in prompt and EXPECTED_TEXT not in prompt
    assert prompt.index(DETAILS) < prompt.index("in my own words") < prompt.index("Make it shorter")


def test_a_save_from_an_old_window_is_refused_but_a_repeated_one_is_not(
    client: TestClient,
    ready: dict,  # type: ignore[type-arg]
) -> None:
    assert save(client, ready["message_id"], NEW_TEXT).status_code == 200
    repeated = save(client, ready["message_id"], NEW_TEXT)  # the first answer was lost on the way
    assert (repeated.status_code, repeated.json()["letter_revision"]) == (200, 1)
    old = save(client, ready["message_id"], "Something else")
    assert (old.status_code, old.json()["error"]["code"]) == (409, "LETTER_CHANGED")


@pytest.mark.parametrize("bad", ["", " \n ", "\x00", "x" * 20_001])
def test_an_empty_or_endless_letter_is_refused(client: TestClient, ready: dict, bad: str) -> None:  # type: ignore[type-arg]
    assert save(client, ready["message_id"], bad).status_code == 422


def test_what_a_windows_page_sends_is_kept_as_plain_lines(client: TestClient, ready: dict) -> None:  # type: ignore[type-arg]
    body = save(client, ready["message_id"], "Dear Madam,\r\nThank\x00 you.\r\n").json()
    assert body["answer"] == "Dear Madam,\nThank you."


def test_a_letter_saved_before_its_parts_were_kept_can_be_changed(
    client: TestClient,
    ready: dict,
    engine: Engine,  # type: ignore[type-arg]
) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE messages SET payload = NULL WHERE kind = 'letter_ready'"))
    body = save(client, ready["message_id"], NEW_TEXT).json()
    assert (body["answer"], body["letter"], body["letter_original"]) == (
        NEW_TEXT,
        None,
        EXPECTED_TEXT,
    )


def test_only_a_finished_letter_of_ones_own_can_be_changed(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(letter=sequence(NEEDS, READY), intent="letter"))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    asked = chat(client, document_id, ASK).json()
    done = chat(client, document_id, DETAILS, conversation_id=asked["conversation_id"]).json()
    assert save(client, asked["message_id"], "Mine").status_code == 404  # the app's questions
    assert save(client, uuid.uuid4(), "Mine").status_code == 404
    with engine.begin() as conn:
        conn.execute(text("UPDATE conversations SET owner_id = 'someone-else'"))
    assert save(client, done["message_id"], "Mine").status_code == 404
