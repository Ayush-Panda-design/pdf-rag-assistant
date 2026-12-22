import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.errors import ProviderError
from app.core.logging import configure_logging, redact
from app.main import create_app
from tests.conftest import FAKE_KEY

PREFIX = "/api/v1"


def test_live_needs_no_dependencies(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_returns_503_when_database_is_down(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/health/ready", headers={"X-Request-ID": "req-123"})
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "DB_UNAVAILABLE"
    assert error["request_id"] == "req-123"


def test_request_id_round_trips(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/health/live", headers={"X-Request-ID": "abc-123"})
    assert response.headers["X-Request-ID"] == "abc-123"


def test_malformed_request_id_is_replaced(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/health/live", headers={"X-Request-ID": "bad id\twith spaces"})
    assert response.headers["X-Request-ID"] != "bad id\twith spaces"
    assert len(response.headers["X-Request-ID"]) == 32


def test_unknown_route_uses_the_error_envelope(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/nope")
    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "NOT_FOUND"
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_unhandled_error_hides_details_and_keeps_request_id(settings: Settings) -> None:
    app = create_app(settings)

    def boom() -> None:
        raise RuntimeError(f"secret {FAKE_KEY}")

    app.add_api_route("/boom", boom)
    response = TestClient(app).get("/boom")
    assert response.status_code == 500
    assert FAKE_KEY not in response.text
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]


def test_log_redaction_masks_key_patterns() -> None:
    assert FAKE_KEY not in redact(f"calling with {FAKE_KEY}")
    assert "[REDACTED]" in redact(f"calling with {FAKE_KEY}")


def test_a_provider_error_logs_its_reason_under_the_request_id(
    settings: Settings, capsys: pytest.CaptureFixture[str], request: pytest.FixtureRequest
) -> None:
    app = create_app(settings)
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    configure_logging("INFO")  # JSON lines to the captured stdout
    request.addfinalizer(lambda: (setattr(root, "handlers", saved[0]), root.setLevel(saved[1])))

    def refused() -> None:
        raise ProviderError(reason=f"HTTP 403 PERMISSION_DENIED: bad key {FAKE_KEY}")

    app.add_api_route("/refused", refused)
    response = TestClient(app).get("/refused")
    assert response.status_code == 502
    body = response.json()["error"]
    assert body["code"] == "PROVIDER_ERROR"
    # The reason stays in the logs. (Not "403": the random request id can contain those digits.)
    assert "PERMISSION_DENIED" not in response.text and "HTTP" not in response.text

    lines = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")
    ]
    failed = [line for line in lines if line["message"] == "request_failed"]
    assert len(failed) == 1
    assert failed[0]["request_id"] == body["request_id"]
    assert failed[0]["code"] == "PROVIDER_ERROR"
    assert failed[0]["reason"].startswith("HTTP 403 PERMISSION_DENIED")
    assert FAKE_KEY not in failed[0]["reason"]
