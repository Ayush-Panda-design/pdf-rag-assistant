import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

FAKE_KEY = "AIzaFAKEFAKEFAKEFAKEFAKEFAKEFAKEFAKE12"
UNREACHABLE_DB = "postgresql+psycopg://rag:rag@127.0.0.1:1/rag"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(Settings.model_fields):
        monkeypatch.delenv(name.upper(), raising=False)


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "database_url": UNREACHABLE_DB,
        "gemini_api_key": FAKE_KEY,
        "gemini_model": "test-model",
        "gemini_embedding_model": "test-embedding-model",
        "embedding_dim": 8,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))
