"""Database tests. They need Postgres with pgvector (docker compose up -d db) and skip otherwise."""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import Chunk
from app.repositories.documents import DocumentRepository

BACKEND = Path(__file__).resolve().parents[1]
BASE_URL = os.environ.get("TEST_DATABASE_BASE_URL", "postgresql+psycopg://rag:rag@localhost:5432")
TEST_DB = "rag_test"
DIM = 768


def _alembic_config() -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    return config


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    admin = create_engine(f"{BASE_URL}/postgres", isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            exists = conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": TEST_DB}
            )
            if not exists:
                conn.execute(text(f"CREATE DATABASE {TEST_DB}"))
    except OperationalError:
        pytest.skip("Postgres is not reachable; run `docker compose up -d db`")
    finally:
        admin.dispose()

    url = f"{BASE_URL}/{TEST_DB}"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DATABASE_URL", url)
        mp.setenv("EMBEDDING_DIM", str(DIM))
        command.downgrade(_alembic_config(), "base")
        command.upgrade(_alembic_config(), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    db_session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield db_session
    db_session.close()
    outer.rollback()
    connection.close()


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
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DATABASE_URL", f"{BASE_URL}/{TEST_DB}")
        mp.setenv("EMBEDDING_DIM", str(DIM))
        command.downgrade(_alembic_config(), "base")
        assert "chunks" not in inspect(engine).get_table_names()
        command.upgrade(_alembic_config(), "head")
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
