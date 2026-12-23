"""A chat can be read back after a reload, a logout or on another device."""

from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.api.deps import get_current_owner
from app.llm.base import LLMMessage
from app.prompt import LETTER_NEEDS_INFO_INTRO, LetterModelOutput, LetterSegmentOutput
from tests.helpers import API, build_app, chat, fake_llm, ready_document
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf
from tests.test_auth import FakeGoogle, signup
from tests.test_qa import extractive

NEEDS = LetterModelOutput(
    working="",
    issues=[],
    status="needs_info",
    questions=["Your full name?", "Which dates?"],
    segments=[],
)
READY = LetterModelOutput(
    working="",
    issues=["Check the dates."],
    status="ready",
    questions=[],
    segments=[
        LetterSegmentOutput(tag="FORMAL", text="Dear Sir,\n", citations=[]),
        LetterSegmentOutput(tag="DOC", text="Leave needs two weeks of notice.", citations=["S1"]),
        LetterSegmentOutput(tag="USER", text="I am Asha.", citations=[]),
    ],
)


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, rate_events CASCADE"))
        conn.execute(text("TRUNCATE documents CASCADE"))


def history(client: TestClient, document_id: str):  # type: ignore[no-untyped-def]
    return client.get(f"{API}/chat/history", params={"document_id": document_id})


def letters_in_order() -> Callable[[Sequence[LLMMessage]], BaseModel]:
    remaining = [NEEDS, READY]
    return lambda _messages: remaining.pop(0)


def test_there_is_nothing_to_show_before_the_first_message(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    assert history(client, document_id).json() == {"conversation_id": None, "items": []}


def test_an_answer_comes_back_as_it_was_first_shown(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    sent = chat(client, document_id, "How many days of annual leave?").json()

    saved = history(client, document_id).json()

    assert saved["conversation_id"] == sent["conversation_id"]
    user, reply = saved["items"]
    assert user == {
        "role": "user",
        "text": "How many days of annual leave?",
        "order": None,
        "response": None,
    }
    assert reply["role"] == "assistant"
    assert reply["response"] == sent


def test_a_letter_chat_keeps_its_colours_questions_and_issues(
    engine: Engine, tmp_path: Path
) -> None:
    app = build_app(tmp_path, llm=fake_llm(letter=letters_in_order(), intent="letter"))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    first = chat(client, document_id, "Write a leave letter").json()
    second = chat(
        client, document_id, "I am Asha, 3 to 7 March", conversation_id=first["conversation_id"]
    ).json()

    items = history(client, document_id).json()["items"]

    assert [i["role"] for i in items] == ["user", "assistant", "user", "assistant"]
    assert items[1]["response"] == first
    assert items[1]["response"]["questions"] == ["Your full name?", "Which dates?"]
    assert items[3]["response"] == second
    assert [s["tag"] for s in items[3]["response"]["letter"]] == ["FORMAL", "DOC", "USER"]
    assert items[3]["response"]["issues"] == ["Check the dates."]


def test_the_rewritten_question_is_kept(engine: Engine, tmp_path: Path) -> None:
    llm = fake_llm(extractive, standalone=lambda _m: "How many days of annual leave do I get?")
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    sent = chat(client, document_id, "and how many days?").json()
    assert sent["interpreted_as"]

    reply = history(client, document_id).json()["items"][1]["response"]
    assert reply["interpreted_as"] == sent["interpreted_as"]


def test_the_chat_can_be_carried_on_from_where_it_was_left(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    chat(client, document_id, "First question")

    restored = history(client, document_id).json()["conversation_id"]
    chat(client, document_id, "Second question", conversation_id=restored)

    items = history(client, document_id).json()["items"]
    assert [i["text"] for i in items if i["role"] == "user"] == [
        "First question",
        "Second question",
    ]


def test_starting_over_shows_the_newest_chat(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    chat(client, document_id, "Old question")
    chat(client, document_id, "New question")  # no conversation_id: a fresh chat

    items = history(client, document_id).json()["items"]
    assert [i["text"] for i in items if i["role"] == "user"] == ["New question"]


def test_every_chat_is_listed_and_can_be_opened_again(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    def listed(who: TestClient) -> list[dict[str, str]]:
        return who.get(f"{API}/chat/conversations", params={"document_id": document_id}).json()  # type: ignore[no-any-return]

    assert listed(client) == []
    first = chat(client, document_id, "How many days of annual leave?").json()
    second = chat(client, document_id, "What about " + "sick leave " * 20).json()
    assert [c["id"] for c in listed(client)] == [
        second["conversation_id"],
        first["conversation_id"],
    ]
    assert listed(client)[1]["title"] == "How many days of annual leave?"
    assert len(listed(client)[0]["title"]) <= 70

    # Going on with the first chat brings it to the top, under the question it began with.
    talk = {"conversation_id": first["conversation_id"]}
    chat(client, document_id, "And for a part-time employee?", **talk)
    assert listed(client)[0] | {"last_message_at": ""} == {
        "id": first["conversation_id"],
        "title": "How many days of annual leave?",
        "last_message_at": "",
    }
    opened = client.get(f"{API}/chat/history", params={"document_id": document_id, **talk}).json()
    assert opened["items"][2]["text"] == "And for a part-time employee?"

    app.dependency_overrides[get_current_owner] = lambda: "someone-else"
    other = TestClient(app)
    assert other.get(f"{API}/chat/conversations?document_id={document_id}").status_code == 404


def test_replies_saved_before_payloads_existed_still_show(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(letter=letters_in_order(), intent="letter"))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    chat(client, document_id, "Write a leave letter")
    with engine.begin() as conn:
        conn.execute(text("UPDATE messages SET payload = NULL"))

    reply = history(client, document_id).json()["items"][1]["response"]

    assert reply["kind"] == "letter_needs_info"
    assert reply["questions"] == ["Your full name?", "Which dates?"]
    assert reply["answer"].startswith(LETTER_NEEDS_INFO_INTRO)


def test_people_only_read_their_own_chats(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive), google=FakeGoogle(), auth_mode="session")
    jane, joe, nobody = TestClient(app), TestClient(app), TestClient(app)
    signup(jane)
    signup(joe, "joe@example.com")
    pdf = make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes()
    document_id = jane.post(
        f"{API}/documents", files={"file": ("p.pdf", pdf, "application/pdf")}
    ).json()["id"]
    app.state.container.worker.run_once()
    chat(jane, document_id, "A private question")

    assert len(history(jane, document_id).json()["items"]) == 2
    assert history(joe, document_id).status_code == 404
    assert history(nobody, document_id).status_code == 401


def test_logging_out_and_in_again_brings_the_chat_back(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive), google=FakeGoogle(), auth_mode="session")
    client = TestClient(app)
    signup(client)
    pdf = make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes()
    document_id = client.post(
        f"{API}/documents", files={"file": ("p.pdf", pdf, "application/pdf")}
    ).json()["id"]
    app.state.container.worker.run_once()
    sent = chat(client, document_id, "Remember this").json()

    assert client.post(f"{API}/auth/logout").status_code == 204
    assert (
        client.post(
            f"{API}/auth/login", json={"email": "jane@example.com", "password": "blue-lantern-42"}
        ).status_code
        == 200
    )

    items = history(client, document_id).json()["items"]
    assert [i["text"] for i in items][0] == "Remember this"
    assert items[1]["response"]["conversation_id"] == sent["conversation_id"]


def test_the_migration_round_trips(engine: Engine) -> None:
    from tests.conftest import run_migration

    run_migration("downgrade", "0002")
    run_migration("upgrade", "head")
    with engine.connect() as conn:
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'messages' AND column_name = 'payload'"
                )
            )
            == 1
        )
