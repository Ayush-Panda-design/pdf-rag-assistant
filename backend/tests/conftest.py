import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.main import create_app

FAKE_KEY = "AIzaFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE12"
UNREACHABLE_DB = "postgresql+psycopg://rag:rag@127.0.0.1:1/rag"

BACKEND = Path(__file__).resolve().parents[1]
BASE_URL = os.environ.get("TEST_DATABASE_BASE_URL", "postgresql+psycopg://rag:rag@localhost:5432")
TEST_DB = "rag_test"
TEST_DB_URL = f"{BASE_URL}/{TEST_DB}"
DIM = 768


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(Settings.model_fields):
        monkeypatch.delenv(name.upper(), raising=False)
    for name in list(os.environ):
        if name.upper().startswith(("GEMINI_API_KEY_", "GEMINI_PROJECT_")):
            monkeypatch.delenv(name)


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "database_url": UNREACHABLE_DB,
        "gemini_api_key": FAKE_KEY,
        "gemini_model": "test-model",
        "gemini_embedding_model": "test-embedding-model",
        "embedding_dim": 8,
        "upload_dir": tempfile.mkdtemp(prefix="rag-uploads-"),
        "worker_enabled": False,
        # Most tests act as one fixed person; the auth and limit tests switch these back.
        "auth_mode": "demo",
        "limit_chat_per_minute": 100_000,
        "limit_chat_per_day": 100_000,
        "limit_uploads_per_day": 100_000,
        "limit_max_documents": 100_000,
        "limit_login_failures_per_email": 100_000,
        "limit_login_failures_per_ip": 100_000,
        "limit_signups_per_ip_per_hour": 100_000,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


def alembic_config() -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    return config


def run_migration(direction: str, revision: str) -> None:
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("DATABASE_URL", TEST_DB_URL)
        mp.setenv("EMBEDDING_DIM", str(DIM))
        getattr(command, direction)(alembic_config(), revision)


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    """A migrated Postgres test database. Skips when Postgres is not running."""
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

    run_migration("downgrade", "base")
    run_migration("upgrade", "head")
    engine = create_engine(TEST_DB_URL)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """A session whose work is rolled back at the end of the test."""
    connection = engine.connect()
    outer = connection.begin()
    db_session = Session(bind=connection, join_transaction_mode="create_savepoint")
    yield db_session
    db_session.close()
    outer.rollback()
    connection.close()
