"""Books built into the app: loaded at startup, readable by everyone, changeable by nobody."""

import json
import threading
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.deps import get_current_owner
from app.llm.base import LLMMessage
from app.prompt import QAModelOutput
from app.rag.fake_embedder import FakeEmbedder
from app.rag.library import LibraryBook, LibraryDamaged, read_library, write_book
from app.rag.ports import Chunk, ExtractedPage
from tests.conftest import DIM
from tests.helpers import API, build_app, chat, count, fake_llm, qa_output, ready_document
from tests.test_letters import ASK, DETAILS, READY, always

RULES = [
    "A dismissed employee may appeal within sixty days of the order.",
    "The Vice-Chancellor holds office for three years.",
    "Recognition of a private school needs an application in the prescribed form.",
]


def make_book(
    root: Path, rules: Sequence[str] = RULES, *, slug: str = "manual", model: str = "fake-embedder"
) -> LibraryBook:
    chunks = [
        Chunk(i, i + 1, i + 1, f"garbled {i}", rule, f"Manual > p{i + 1}\n{rule}")
        for i, rule in enumerate(rules)
    ]
    embedder = FakeEmbedder(dimension=DIM)
    return write_book(
        root,
        slug=slug,
        filename="The Example Manual",
        pages=[ExtractedPage(i + 1, rule) for i, rule in enumerate(rules)],
        chunks=chunks,
        vectors=embedder.embed_documents([c.indexed_text for c in chunks]),
        embedding_model=model,
        topics=["Appeals", "Recognition"],
    )


def answer_first_source(messages: Sequence[LLMMessage]) -> QAModelOutput:
    return qa_output(answer="Within sixty days.", citations=["S1"])


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


def app_with(tmp_path: Path, *books: LibraryBook, **kwargs: Any) -> FastAPI:
    app = build_app(tmp_path, books=books, **kwargs)
    app.state.container.library.load()
    return app


def act_as(app: FastAPI, owner: str) -> TestClient:
    app.dependency_overrides[get_current_owner] = lambda: owner
    return TestClient(app)


def rows(engine: Engine, sql: str) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text(sql)).all())


# --- the files --------------------------------------------------------------------------------


def test_a_book_is_read_back_as_it_was_written(tmp_path: Path) -> None:
    make_book(tmp_path)
    [book] = read_library(tmp_path)
    chunks = list(book.chunks())
    assert [c.raw_text for c, _ in chunks] == RULES
    assert chunks[1][0].indexed_text == f"Manual > p2\n{RULES[1]}"
    assert book.pages() == [(i + 1, rule) for i, rule in enumerate(RULES)]
    original = FakeEmbedder(dimension=DIM).embed_documents([chunks[0][0].indexed_text])[0]
    assert chunks[0][1] == pytest.approx(original, abs=1e-3)


def test_a_damaged_file_is_refused(tmp_path: Path) -> None:
    book = make_book(tmp_path)
    data = bytearray((book.folder / "vectors.bin").read_bytes())
    data[0] ^= 1
    (book.folder / "vectors.bin").write_bytes(bytes(data))
    with pytest.raises(LibraryDamaged):
        list(book.chunks())


def test_the_shipped_books_are_complete() -> None:
    books = read_library()
    assert "odisha-education-manual" in [b.slug for b in books]
    for book in books:
        pages = book.pages()
        assert [n for n, _ in pages] == list(range(1, book.page_count + 1))
        total = 0
        for index, (chunk, vector) in enumerate(book.chunks()):
            assert chunk.chunk_index == index and len(vector) == book.embedding_dim
            total += 1
        assert total == book.chunk_count
        assert book.topics and all(len(topic) <= 60 for topic in book.topics)


# --- reading ----------------------------------------------------------------------------------


def test_everyone_sees_the_book_and_can_ask_about_it(engine: Engine, tmp_path: Path) -> None:
    book = make_book(tmp_path / "lib")
    app = app_with(tmp_path, book, llm=fake_llm(answer_first_source))
    for owner in ("officer-a", "officer-b"):
        client = act_as(app, owner)
        [listed] = client.get(f"{API}/documents").json()
        assert listed["id"] == str(book.document_id)
        assert (listed["filename"], listed["status"]) == ("The Example Manual", "ready")
        assert listed["built_in"] is True and listed["page_count"] == 3
        assert client.get(f"{API}/documents/{listed['id']}").json() == listed
        topics = client.get(f"{API}/documents/{listed['id']}/topics").json()["topics"]
        assert topics == ["Appeals", "Recognition"]
        reply = chat(client, listed["id"], "When may a dismissed employee appeal?").json()
        assert reply["kind"] == "answer" and reply["citations"][0]["page_start"] == 1
        hits = client.post(
            f"{API}/documents/{listed['id']}/search", json={"query": "dismissed employee appeal"}
        ).json()["results"]
        assert hits[0]["text"] == RULES[0]


def test_each_persons_chat_about_the_book_stays_their_own(engine: Engine, tmp_path: Path) -> None:
    book = make_book(tmp_path / "lib")
    app = app_with(tmp_path, book, llm=fake_llm(answer_first_source))
    mine = chat(act_as(app, "officer-a"), str(book.document_id), "When to appeal?").json()
    other = act_as(app, "officer-b")
    history = other.get(f"{API}/chat/history?document_id={book.document_id}").json()
    assert history == {"conversation_id": None, "items": []}
    stolen = chat(
        other, str(book.document_id), "And then?", conversation_id=mine["conversation_id"]
    )
    assert stolen.status_code == 404
    assert rows(engine, "SELECT DISTINCT owner_id FROM conversations") == [("officer-a",)]


def test_a_letter_can_be_written_from_the_book_and_downloaded(
    engine: Engine, tmp_path: Path
) -> None:
    book = make_book(tmp_path / "lib")
    app = app_with(tmp_path, book, llm=fake_llm(letter=always(READY), intent="letter"))
    client = act_as(app, "officer-a")
    reply = chat(client, str(book.document_id), f"{ASK}. {DETAILS}").json()
    assert reply["kind"] == "letter_ready"
    url = f"{API}/chat/messages/{reply['message_id']}/letter.docx"
    assert client.get(url).status_code == 200
    assert act_as(app, "officer-b").get(url).status_code == 404


def test_own_documents_stay_private_and_come_after_the_book(engine: Engine, tmp_path: Path) -> None:
    book = make_book(tmp_path / "lib")
    app = app_with(tmp_path, book)
    act_as(app, "officer-a")
    own = ready_document(app, tmp_path)
    listed = act_as(app, "officer-a").get(f"{API}/documents").json()
    assert [(d["id"], d["built_in"]) for d in listed] == [
        (str(book.document_id), True),
        (own, False),
    ]
    other = act_as(app, "officer-b")
    assert [d["id"] for d in other.get(f"{API}/documents").json()] == [str(book.document_id)]
    assert other.get(f"{API}/documents/{own}").status_code == 404


def test_nobody_can_delete_the_book_and_a_draft_from_it_stays_with_its_officer(
    engine: Engine, tmp_path: Path
) -> None:
    book = make_book(tmp_path / "lib")
    app = app_with(tmp_path, book)
    client = act_as(app, "officer-a")
    assert client.delete(f"{API}/documents/{book.document_id}").status_code == 404
    drafted = client.post(f"{API}/drafts", json={"document_id": str(book.document_id)})
    assert drafted.status_code == 201
    draft = drafted.json()
    assert draft["pages_total"] is None  # the book is never read as if it were the court's order
    assert not {f["status"] for f in draft["fields"]} & {"found", "check"}
    other = act_as(app, "officer-b")
    assert other.get(f"{API}/drafts/{draft['id']}").status_code == 404
    assert count(engine, "chunks") == 3


def test_the_book_does_not_use_up_anyones_document_limit(engine: Engine, tmp_path: Path) -> None:
    app = app_with(tmp_path, make_book(tmp_path / "lib"))
    usage = app.state.container.usage_service
    with app.state.session_factory() as session:
        assert usage(session).snapshot("officer-a").documents.used == 0


# --- loading ----------------------------------------------------------------------------------


def test_starting_again_loads_nothing_twice(engine: Engine, tmp_path: Path) -> None:
    book = make_book(tmp_path / "lib")
    app = app_with(tmp_path, book)
    before = rows(engine, "SELECT id FROM chunks ORDER BY id")
    app.state.container.library.load()
    assert rows(engine, "SELECT id FROM chunks ORDER BY id") == before


def test_a_new_edition_replaces_the_text_and_keeps_the_chats(
    engine: Engine, tmp_path: Path
) -> None:
    old = make_book(tmp_path / "lib")
    app = app_with(tmp_path, old, llm=fake_llm(answer_first_source))
    chat(act_as(app, "officer-a"), str(old.document_id), "When to appeal?")
    new = make_book(tmp_path / "lib", ["An appeal must be filed within ninety days."])
    app = app_with(tmp_path, new)
    assert new.document_id == old.document_id
    assert [r[0] for r in rows(engine, "SELECT raw_text FROM chunks")] == [
        "An appeal must be filed within ninety days."
    ]
    assert count(engine, "document_pages") == 1 and count(engine, "conversations") == 1


def test_a_book_made_with_another_embedding_model_is_hidden_until_it_fits_again(
    engine: Engine, tmp_path: Path
) -> None:
    book = make_book(tmp_path / "lib")
    app = app_with(tmp_path, book, llm=fake_llm(answer_first_source))
    chat(act_as(app, "officer-a"), str(book.document_id), "When to appeal?")

    other = app_with(tmp_path, book, embedder=FakeEmbedder(dimension=DIM, model_name="another"))
    client = act_as(other, "officer-a")
    assert client.get(f"{API}/documents").json() == []
    assert chat(client, str(book.document_id)).status_code == 404

    again = app_with(tmp_path, book)
    assert [d["status"] for d in act_as(again, "officer-a").get(f"{API}/documents").json()] == [
        "ready"
    ]
    assert count(engine, "conversations") == 1


def test_a_book_removed_from_the_app_disappears(engine: Engine, tmp_path: Path) -> None:
    app_with(tmp_path, make_book(tmp_path / "lib"))
    app = app_with(tmp_path)
    assert act_as(app, "officer-a").get(f"{API}/documents").json() == []


def test_while_loading_it_is_shown_as_being_prepared(engine: Engine, tmp_path: Path) -> None:
    book = make_book(tmp_path / "lib")
    (book.folder / "vectors.bin").write_bytes(b"")
    app = build_app(tmp_path, books=[book])
    app.state.container.library.run(threading.Event())  # damaged: logged, and does not raise
    client = act_as(app, "officer-a")
    assert [d["status"] for d in client.get(f"{API}/documents").json()] == ["processing"]
    assert chat(client, str(book.document_id)).status_code == 409
    assert count(engine, "chunks") == 0


def test_two_servers_starting_together_load_it_once(engine: Engine, tmp_path: Path) -> None:
    book = make_book(tmp_path / "lib")
    loaders = [build_app(tmp_path, books=[book]).state.container.library for _ in range(3)]
    threads = [loader.start(threading.Event()) for loader in loaders]
    for thread in threads:
        thread.join(timeout=20)
    assert count(engine, "documents") == 1 and count(engine, "chunks") == 3


def test_the_app_loads_its_books_when_it_starts(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, books=[make_book(tmp_path / "lib")], worker_enabled=False)
    app.dependency_overrides[get_current_owner] = lambda: "officer-a"
    with TestClient(app) as client:
        for _ in range(100):
            listed = client.get(f"{API}/documents").json()
            if listed and listed[0]["status"] == "ready":
                break
            time.sleep(0.05)
        assert [d["status"] for d in listed] == ["ready"]


def test_the_document_id_does_not_change_between_builds(tmp_path: Path) -> None:
    """People's saved chats refer to it."""
    assert make_book(tmp_path, slug="odisha-education-manual").document_id == uuid.UUID(
        "b39b4269-8e65-5f44-87b4-45a5eb0a7eee"
    )
    manifest = json.loads((tmp_path / "odisha-education-manual/manifest.json").read_text())
    assert manifest["chunk_count"] == 3


def test_asking_which_files_there_are_on_the_book(engine: Engine, tmp_path: Path) -> None:
    book = make_book(tmp_path / "lib")
    app = app_with(tmp_path, book, llm=fake_llm(answer_first_source, intent="about_files"))
    client = act_as(app, "officer-a")
    first = chat(client, str(book.document_id), "which files do I have here?").json()["answer"]
    assert "built into the app" in first and "not uploaded any" in first
    ready_document(app, tmp_path)
    second = chat(client, str(book.document_id), "which files do I have here?").json()["answer"]
    assert "You have uploaded 1 document:" in second and "policy.pdf" in second
