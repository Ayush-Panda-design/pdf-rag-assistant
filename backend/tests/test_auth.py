"""Accounts end to end: sign up, sign in, sessions, Google, isolation, and abuse limits."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.errors import GoogleAuthFailed
from app.services.auth import GoogleIdentity
from tests.helpers import API, build_app
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf

PASSWORD = "blue-lantern-42"


class FakeGoogle:
    """Stands in for Google: the credential 'good:<sub>:<email>' is valid, anything else is not."""

    def verify(self, credential: str) -> GoogleIdentity:
        parts = credential.split(":")
        if parts[0] not in {"good", "unverified"} or len(parts) != 3:
            raise GoogleAuthFailed()
        return GoogleIdentity(
            sub=parts[1],
            email=parts[2],
            email_verified=parts[0] == "good",
            name="Gina Google",
            picture="pic",
        )


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, rate_events CASCADE"))
        conn.execute(text("TRUNCATE documents CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> Iterator[FastAPI]:
    yield build_app(
        tmp_path, google=FakeGoogle(), auth_mode="session", google_client_id="client-id"
    )


def signup(client: TestClient, email: str = "Jane@Example.com", password: str = PASSWORD):  # noqa: ANN201
    return client.post(
        f"{API}/auth/signup", json={"email": email, "password": password, "name": "Jane"}
    )


def test_everything_needs_a_session(app: FastAPI) -> None:
    client = TestClient(app)
    for method, path in [
        ("get", "/documents"),
        ("post", "/chat"),
        ("get", "/auth/me"),
        ("get", "/auth/usage"),
    ]:
        response = getattr(client, method)(f"{API}{path}")
        assert response.status_code == 401, path
        assert response.json()["error"]["code"] == "UNAUTHENTICATED"
    assert client.get(f"{API}/health/live").status_code == 200
    assert client.get(f"{API}/auth/config").json() == {
        "mode": "session",
        "google_client_id": "client-id",
        "password_min_length": 8,
    }


def test_signup_signs_you_in_with_a_safe_cookie(app: FastAPI) -> None:
    client = TestClient(app)
    response = signup(client)

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "jane@example.com" and body["name"] == "Jane"
    assert body["has_password"] is True and body["has_google"] is False
    assert "password" not in str(body).lower().replace("has_password", "")
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    assert response.headers["cache-control"] == "no-store"
    assert client.get(f"{API}/auth/me").json()["email"] == "jane@example.com"
    assert client.get(f"{API}/documents").status_code == 200


def test_the_database_keeps_no_password_and_no_raw_token(app: FastAPI, engine: Engine) -> None:
    client = TestClient(app)
    token = signup(client).cookies.get("pdfrag_session")
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT password_hash FROM users")).scalar_one()
        hashes = [r[0] for r in conn.execute(text("SELECT token_hash FROM auth_sessions"))]
    assert stored.startswith("scrypt$") and PASSWORD not in stored
    assert token and token not in hashes and len(hashes) == 1


@pytest.mark.parametrize(
    ("email", "password", "code"),
    [
        ("not-an-email", PASSWORD, "VALIDATION_ERROR"),
        ("a@b.co", "short", "WEAK_PASSWORD"),
        ("a@b.co", "password123", "WEAK_PASSWORD"),
    ],
)
def test_signup_rejects_bad_input(app: FastAPI, email: str, password: str, code: str) -> None:
    response = signup(TestClient(app), email, password)
    assert response.status_code == 422 and response.json()["error"]["code"] == code


def test_an_email_can_only_register_once_whatever_its_case(app: FastAPI) -> None:
    assert signup(TestClient(app)).status_code == 200
    again = signup(TestClient(app), "JANE@example.COM")
    assert again.status_code == 409 and again.json()["error"]["code"] == "EMAIL_TAKEN"


def test_login_and_logout(app: FastAPI) -> None:
    signup(TestClient(app))
    client = TestClient(app)
    wrong = client.post(f"{API}/auth/login", json={"email": "jane@example.com", "password": "nope"})
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert client.get(f"{API}/auth/me").status_code == 401

    ok = client.post(
        f"{API}/auth/login", json={"email": " JANE@example.com ", "password": PASSWORD}
    )
    assert ok.status_code == 200
    assert client.get(f"{API}/auth/me").status_code == 200

    assert client.post(f"{API}/auth/logout").status_code == 204
    assert client.get(f"{API}/auth/me").status_code == 401


def test_a_wrong_password_and_an_unknown_email_look_the_same(app: FastAPI) -> None:
    signup(TestClient(app))
    client = TestClient(app)
    one = client.post(f"{API}/auth/login", json={"email": "jane@example.com", "password": "x"})
    two = client.post(f"{API}/auth/login", json={"email": "nobody@example.com", "password": "x"})
    assert one.status_code == two.status_code == 401
    assert one.json()["error"]["message"] == two.json()["error"]["message"]


def test_repeated_wrong_passwords_lock_that_account_for_a_while(
    engine: Engine, tmp_path: Path
) -> None:
    app = build_app(tmp_path, auth_mode="session", limit_login_failures_per_email=3)
    signup(TestClient(app))
    client = TestClient(app)
    body = {"email": "jane@example.com", "password": "wrong-password"}
    assert [client.post(f"{API}/auth/login", json=body).status_code for _ in range(3)] == [401] * 3

    blocked = client.post(f"{API}/auth/login", json={**body, "password": PASSWORD})

    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "RATE_LIMITED"
    assert int(blocked.headers["retry-after"]) > 0


def test_signups_from_one_address_are_limited(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, auth_mode="session", limit_signups_per_ip_per_hour=2)
    client = TestClient(app)
    assert signup(client, "a1@example.com").status_code == 200
    assert signup(client, "a2@example.com").status_code == 200
    assert signup(client, "a3@example.com").status_code == 429


def test_sessions_expire(app: FastAPI, engine: Engine) -> None:
    client = TestClient(app)
    signup(client)
    with engine.begin() as conn:
        conn.execute(text("UPDATE auth_sessions SET expires_at = now() - interval '1 second'"))
    assert client.get(f"{API}/auth/me").status_code == 401


def test_a_forged_or_cleared_cookie_is_refused(app: FastAPI) -> None:
    client = TestClient(app)
    client.cookies.set("pdfrag_session", "forged-value")
    assert client.get(f"{API}/auth/me").status_code == 401


def test_logout_everywhere_ends_every_browser(app: FastAPI) -> None:
    first = TestClient(app)
    signup(first)
    second = TestClient(app)
    second.post(f"{API}/auth/login", json={"email": "jane@example.com", "password": PASSWORD})
    assert second.get(f"{API}/auth/me").status_code == 200

    assert first.post(f"{API}/auth/logout-all").status_code == 204

    assert second.get(f"{API}/auth/me").status_code == 401


def test_people_only_see_their_own_documents(app: FastAPI, tmp_path: Path) -> None:
    jane, joe = TestClient(app), TestClient(app)
    signup(jane)
    signup(joe, "joe@example.com")
    pdf = make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes()
    uploaded = jane.post(f"{API}/documents", files={"file": ("p.pdf", pdf, "application/pdf")})
    assert uploaded.status_code == 202
    document_id = uploaded.json()["id"]

    assert [d["id"] for d in jane.get(f"{API}/documents").json()] == [document_id]
    assert joe.get(f"{API}/documents").json() == []
    assert joe.get(f"{API}/documents/{document_id}").status_code == 404
    assert joe.delete(f"{API}/documents/{document_id}").status_code == 404


def test_a_request_from_another_website_is_refused(app: FastAPI) -> None:
    client = TestClient(app)
    signup(client)
    evil = {"Origin": "https://evil.example"}

    assert client.post(f"{API}/auth/logout-all", headers=evil).status_code == 403
    assert (
        client.post(
            f"{API}/auth/login",
            headers=evil,
            json={"email": "jane@example.com", "password": PASSWORD},
        ).status_code
        == 403
    )
    assert client.get(f"{API}/auth/me", headers=evil).status_code == 200  # reading is harmless


# --- Google -----------------------------------------------------------------------------------


def test_google_creates_an_account_and_signs_in(app: FastAPI) -> None:
    client = TestClient(app)
    response = client.post(f"{API}/auth/google", json={"credential": "good:sub-1:gina@example.com"})

    assert response.status_code == 200
    body = response.json()
    assert body["email"] == "gina@example.com" and body["name"] == "Gina Google"
    assert body["has_google"] is True and body["has_password"] is False
    assert client.get(f"{API}/auth/me").status_code == 200
    # A second time signs in to the same account instead of making another.
    again = TestClient(app)
    assert (
        again.post(f"{API}/auth/google", json={"credential": "good:sub-1:gina@example.com"}).json()[
            "id"
        ]
        == body["id"]
    )


def test_google_links_to_an_existing_account_with_the_same_verified_email(app: FastAPI) -> None:
    password_user = signup(TestClient(app)).json()
    client = TestClient(app)
    response = client.post(f"{API}/auth/google", json={"credential": "good:sub-9:jane@example.com"})

    assert response.json()["id"] == password_user["id"]
    assert response.json()["has_google"] is True and response.json()["has_password"] is True


@pytest.mark.parametrize("credential", ["bad", "unverified:sub-2:x@example.com", "good:only-two"])
def test_google_refuses_bad_or_unverified_credentials(app: FastAPI, credential: str) -> None:
    padded = credential if len(credential) >= 10 else credential + "0123456789"
    response = TestClient(app).post(f"{API}/auth/google", json={"credential": padded})
    assert response.status_code == 401 and response.json()["error"]["code"] == "GOOGLE_AUTH_FAILED"


def test_a_google_only_account_cannot_sign_in_with_a_password(app: FastAPI) -> None:
    client = TestClient(app)
    client.post(f"{API}/auth/google", json={"credential": "good:sub-1:gina@example.com"})
    response = TestClient(app).post(
        f"{API}/auth/login", json={"email": "gina@example.com", "password": PASSWORD}
    )
    assert response.status_code == 401


def test_google_is_refused_when_it_is_not_set_up(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, auth_mode="session")
    response = TestClient(app).post(
        f"{API}/auth/google", json={"credential": "good:sub-1:gina@example.com"}
    )
    assert response.status_code == 401
    assert TestClient(app).get(f"{API}/auth/config").json()["google_client_id"] is None
