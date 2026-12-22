"""Database tests. They need Postgres with pgvector (docker compose up -d db) and skip otherwise."""

import uuid

import pytest
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import Chunk
from app.repositories.documents import DocumentRepository
from tests.conftest import DIM, run_migration


def test_migration_creates_tables_and_vector_and_text_indexes(engine: Engine) -> None:
    tables = set(inspect(engine).get_table_names())
    assert {"documents", "jobs", "chunks", "conversations", "messages"} <= tables
    with engine.connect() as conn:
        definitions = " ".join(
            conn.scalars(text("SELECT indexdef FROM pg_indexes WHERE tablename = 'chunks'"))
        )
    assert "USING hnsw" in definitions and "vector_cosine_ops" in definitions
    assert "USING gin" in definitions


def test_migration_downgrade_then_upgrade_round_trips(engine: Engine) -> None:
    run_migration("downgrade", "base")
    assert "chunks" not in inspect(engine).get_table_names()
    run_migration("upgrade", "head")
    assert "chunks" in inspect(engine).get_table_names()


def test_owner_cannot_see_another_owners_document(session: Session) -> None:
    repo = DocumentRepository(session)
    document = repo.add(owner_id="owner-a", filename="a.pdf", sha256="a" * 64)

    assert repo.get(owner_id="owner-a", document_id=document.id).id == document.id
    with pytest.raises(NotFoundError):
        repo.get(owner_id="owner-b", document_id=document.id)
    assert repo.list_for_owner(owner_id="owner-b") == []


def test_same_owner_cannot_store_the_same_file_twice(session: Session) -> None:
    repo = DocumentRepository(session)
    repo.add(owner_id="owner-a", filename="a.pdf", sha256="b" * 64)
    repo.add(owner_id="owner-b", filename="a.pdf", sha256="b" * 64)  # different owner is fine
    with pytest.raises(IntegrityError):
        repo.add(owner_id="owner-a", filename="again.pdf", sha256="b" * 64)
    session.rollback()


def test_chunk_gets_full_text_vector_and_accepts_embedding(session: Session) -> None:
    document = DocumentRepository(session).add(owner_id="o", filename="f.pdf", sha256="c" * 64)
    session.add(
        Chunk(
            document_id=document.id,
            owner_id="o",
            chunk_index=0,
            page_start=1,
            page_end=1,
            raw_text="Annual leave is 20 days.",
            indexed_text="Policy > Leave > p1\nAnnual leave is 20 days.",
            embedding=[0.1] * DIM,
        )
    )
    session.flush()
    hits = session.scalar(
        text(
            "SELECT count(*) FROM chunks WHERE tsv @@ websearch_to_tsquery('english', 'annual leave')"
        )
    )
    assert hits == 1


def test_failed_chunk_insert_leaves_no_partial_rows(engine: Engine) -> None:
    with engine.connect() as conn:
        document_id = uuid.uuid4()
        with pytest.raises(IntegrityError), conn.begin():
            conn.execute(
                text(
                    "INSERT INTO documents (id, owner_id, filename, sha256) VALUES (:i, 'o', 'f', :s)"
                ),
                {"i": document_id, "s": "d" * 64},
            )
            # Missing required embedding: the whole transaction, including the document, rolls back.
            conn.execute(
                text(
                    "INSERT INTO chunks (document_id, owner_id, chunk_index, page_start, page_end,"
                    " raw_text, indexed_text) VALUES (:i, 'o', 0, 1, 1, 'x', 'x')"
                ),
                {"i": document_id},
            )
        assert (
            conn.scalar(text("SELECT count(*) FROM documents WHERE id = :i"), {"i": document_id})
            == 0
        )


def test_a_model_call_record_must_belong_to_a_chat_or_a_draft(engine: Engine) -> None:
    with pytest.raises(IntegrityError, match="ck_generations_parent"), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO generations (id, owner_id, kind, model, prompt_version, prompt_hash,"
                " schema_hash, temperature, retrieved_chunk_ids, outcome, output, created_at)"
                " VALUES (:id, 'o', 'qa', 'm', 'v', 'h', 'h', 0, '[]', 'ok', '{}', now())"
            ),
            {"id": uuid.uuid4()},
        )
