"""The admin dashboard: only emails in ADMIN_EMAILS get in, and it never shows secrets."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.helpers import API, build_app, chat, fake_llm, upload
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf
from tests.test_qa import extractive

PASSWORD = "blue-lantern-42"
ADMIN = "boss@example.com"


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, rate_events, admin_audit CASCADE"))
        conn.execute(text("TRUNCATE documents CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> Iterator[FastAPI]:
    yield build_app(
        tmp_path,
        llm=fake_llm(extractive),
        auth_mode="session",
        admin_emails=f" {ADMIN.upper()} , other@x.com",
    )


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


# --- viewing what a user uploaded and chatted ---------------------------------------------


def user_with_a_chat(app: FastAPI, tmp_path: Path, email: str = "jane@example.com"):  # noqa: ANN201
    """A signed-up user who uploaded a PDF and asked one question: (client, user, doc, chat)."""
    client = sign_up(app, email)
    pdf = make_pdf(LEAVE_POLICY, tmp_path / "policy.pdf").read_bytes()
    document_id = str(upload(client, pdf, "jane-leave-policy.pdf")["id"])
    app.state.container.worker.run_once()
    reply = chat(client, document_id, "How many days of annual leave?").json()
    user_id = client.get(f"{API}/auth/me").json()["id"]
    return client, user_id, document_id, reply["conversation_id"]


def test_the_user_list_counts_documents_and_messages(app: FastAPI, tmp_path: Path) -> None:
    _, user_id, _, _ = user_with_a_chat(app, tmp_path)
    admin = sign_up(app, ADMIN)
    row = next(u for u in admin.get(f"{API}/admin/users").json()["users"] if u["id"] == user_id)
    assert (row["documents"], row["messages"]) == (1, 1)
    assert row["last_active_at"] is not None


def test_the_admin_can_read_what_a_user_uploaded_and_asked(app: FastAPI, tmp_path: Path) -> None:
    _, user_id, document_id, conversation_id = user_with_a_chat(app, tmp_path)
    admin = sign_up(app, ADMIN)

    detail = admin.get(f"{API}/admin/users/{user_id}").json()
    assert [d["filename"] for d in detail["documents"]] == ["jane-leave-policy.pdf"]
    assert detail["conversations"][0]["id"] == conversation_id
    assert detail["conversations"][0]["messages"] == 2

    path = f"{API}/admin/users/{user_id}/conversations/{conversation_id}"
    chat_view = admin.get(path).json()
    assert [m["role"] for m in chat_view["messages"]] == ["user", "assistant"]
    assert chat_view["messages"][0]["content"] == "How many days of annual leave?"

    text_view = admin.get(f"{API}/admin/users/{user_id}/documents/{document_id}").json()
    assert "leave" in " ".join(c["text"] for c in text_view["chunks"]).lower()


def test_opening_a_users_data_is_written_to_the_audit_log(app: FastAPI, tmp_path: Path) -> None:
    _, user_id, document_id, conversation_id = user_with_a_chat(app, tmp_path)
    admin = sign_up(app, ADMIN)
    admin.get(f"{API}/admin/users/{user_id}")
    admin.get(f"{API}/admin/users/{user_id}/conversations/{conversation_id}")
    admin.get(f"{API}/admin/users/{user_id}/documents/{document_id}")
    entries = admin.get(f"{API}/admin/audit").json()
    assert [e["action"] for e in entries] == ["view_document", "view_conversation", "view_user"]
    assert all(e["admin_email"] == ADMIN and e["target_user_id"] == user_id for e in entries)


def test_listing_users_is_not_logged(app: FastAPI) -> None:
    admin = sign_up(app, ADMIN)
    admin.get(f"{API}/admin/users")
    assert admin.get(f"{API}/admin/audit").json() == []


def test_a_normal_user_cannot_read_anyone_elses_data_or_the_audit_log(
    app: FastAPI, tmp_path: Path
) -> None:
    _, user_id, document_id, conversation_id = user_with_a_chat(app, tmp_path)
    other = sign_up(app, "mallory@example.com")
    for path in (
        f"/admin/users/{user_id}",
        f"/admin/users/{user_id}/documents/{document_id}",
        f"/admin/users/{user_id}/conversations/{conversation_id}",
        "/admin/audit",
    ):
        response = other.get(f"{API}{path}")
        assert response.status_code == 403, path
        assert "leave" not in response.text.lower()


def test_a_chat_cannot_be_opened_through_the_wrong_user(app: FastAPI, tmp_path: Path) -> None:
    _, _, document_id, conversation_id = user_with_a_chat(app, tmp_path)
    admin = sign_up(app, ADMIN)
    other_id = admin.get(f"{API}/auth/me").json()["id"]
    base = f"{API}/admin/users/{other_id}"
    assert admin.get(f"{base}/conversations/{conversation_id}").status_code == 404
    assert admin.get(f"{base}/documents/{document_id}").status_code == 404


def test_a_bad_id_is_a_404_not_a_crash(app: FastAPI) -> None:
    admin = sign_up(app, ADMIN)
    assert admin.get(f"{API}/admin/users/not-a-uuid").status_code == 404
