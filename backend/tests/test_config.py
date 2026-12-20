import pytest
from pydantic import ValidationError

from app.core.config import Settings
from tests.conftest import FAKE_KEY, make_settings


def test_missing_database_url_stops_startup() -> None:
    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_missing_provider_values_are_listed_by_env_name() -> None:
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, database_url="postgresql+psycopg://x@h/d")  # type: ignore[call-arg]
    message = str(exc.value)
    for name in ("GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_EMBEDDING_MODEL", "EMBEDDING_DIM"):
        assert name in message


def test_empty_env_value_counts_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x@h/d")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    with pytest.raises(ValidationError, match="GEMINI_API_KEY"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_overlap_must_be_smaller_than_chunk_size() -> None:
    with pytest.raises(ValidationError, match="CHUNK_OVERLAP_CHARS"):
        make_settings(chunk_size_chars=100, chunk_overlap_chars=100)


def test_repr_never_contains_the_key() -> None:
    settings = make_settings()
    assert FAKE_KEY not in repr(settings)
    assert FAKE_KEY not in str(settings.model_dump())


def test_cors_origins_are_split_on_commas() -> None:
    settings = make_settings(cors_origins="http://a.test, http://b.test")
    assert settings.cors_origin_list == ["http://a.test", "http://b.test"]


def test_demo_sign_in_is_refused_in_production() -> None:
    with pytest.raises(ValidationError, match="AUTH_MODE=demo"):
        make_settings(environment="production", auth_mode="demo", cookie_secure=True)


def test_production_requires_secure_cookies() -> None:
    with pytest.raises(ValidationError, match="COOKIE_SECURE"):
        make_settings(environment="production", auth_mode="session", cookie_secure=False)


def test_samesite_none_requires_secure_cookies() -> None:
    with pytest.raises(ValidationError, match="COOKIE_SAMESITE"):
        make_settings(cookie_samesite="none", cookie_secure=False)


def test_a_safe_production_setup_is_accepted() -> None:
    settings = make_settings(environment="production", auth_mode="session", cookie_secure=True)
    assert settings.auth_mode == "session"
