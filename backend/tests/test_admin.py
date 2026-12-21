"""The admin dashboard: only emails in ADMIN_EMAILS get in, and it never shows secrets."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.helpers import API, build_app

PASSWORD = "blue-lantern-42"
ADMIN = "boss@example.com"


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, rate_events CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> Iterator[FastAPI]:
    yield build_app(tmp_path, auth_mode="session", admin_emails=f" {ADMIN.upper()} , other@x.com")


def sign_up(app: FastAPI, email: str) -> TestClient:
    client = TestClient(app)
    response = client.post(
        f"{API}/auth/signup", json={"email": email, "password": PASSWORD, "name": "Test"}
    )
    assert response.status_code == 200
    return client


def test_signed_out_visitors_are_refused(app: FastAPI) -> None:
    assert TestClient(app).get(f"{API}/admin/users").status_code == 401


def test_a_normal_user_gets_403_and_no_data(app: FastAPI) -> None:
    client = sign_up(app, "jane@example.com")
    response = client.get(f"{API}/admin/users")
    assert response.status_code == 403
    assert "jane@example.com" not in response.text


def test_the_listed_admin_sees_every_user_newest_login_first(app: FastAPI) -> None:
    sign_up(app, "first@example.com")
    admin = sign_up(app, ADMIN)  # a different case from the allow-list still matches
    body = admin.get(f"{API}/admin/users").json()
    assert body["total"] == 2 and body["signed_in_ever"] == 2
    assert [u["email"] for u in body["users"]] == [ADMIN, "first@example.com"]
    assert body["users"][0]["signs_in_with"] == ["password"]


def test_no_secrets_are_returned(app: FastAPI) -> None:
    admin = sign_up(app, ADMIN)
    text_ = admin.get(f"{API}/admin/users").text.lower()
    assert "hash" not in text_ and PASSWORD not in text_ and "google_sub" not in text_


def test_me_tells_the_page_whether_to_show_the_admin_link(app: FastAPI) -> None:
    assert sign_up(app, ADMIN).get(f"{API}/auth/me").json()["is_admin"] is True
    assert sign_up(app, "jane@example.com").get(f"{API}/auth/me").json()["is_admin"] is False


def test_an_empty_allow_list_means_nobody_is_admin(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, auth_mode="session", admin_emails="")
    client = sign_up(app, ADMIN)
    assert client.get(f"{API}/admin/users").status_code == 403


def test_users_who_never_signed_in_are_counted_but_listed_last(
    app: FastAPI, engine: Engine
) -> None:
    admin = sign_up(app, ADMIN)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, name, google_sub) VALUES (gen_random_uuid(), 'idle@x.com', 'Idle', 'sub-1')"
            )
        )
    body = admin.get(f"{API}/admin/users").json()
    assert body["total"] == 2 and body["signed_in_ever"] == 1
    assert body["users"][-1]["email"] == "idle@x.com" and body["users"][-1]["last_login_at"] is None
