"""Embedding work shared between Gemini keys of different Google projects. Google is mocked."""

import json
import logging
import threading
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from pydantic import ValidationError
from sqlalchemy import Engine, text

from app.container import build_embedder, gemini_credentials
from app.core.config import Settings
from app.core.errors import AppError, ProviderBusy, ProviderError, ProviderQuotaExhausted
from app.core.logging import JsonFormatter
from app.core.provider_errors import ProviderCredentialRejected, TransientProviderError
from app.rag.gemini_embedder import GeminiEmbedder
from app.rag.gemini_keys import GeminiCredential, GeminiKeyManager
from tests.conftest import DIM, make_settings
from tests.helpers import API, build_app, upload
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf

A, B, C = "project-a", "project-b", "project-c"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def api_error(code: int, message: str, **detail: Any) -> genai_errors.APIError:
    status = {429: "RESOURCE_EXHAUSTED", 403: "PERMISSION_DENIED", 400: "INVALID_ARGUMENT"}
    details = [detail] if detail else []
    error = {"code": code, "status": status.get(code, ""), "message": message, "details": details}
    return genai_errors.APIError(code, {"error": error})


def quota(period: str) -> genai_errors.APIError:
    return api_error(
        429,
        "Quota exceeded",
        violations=[{"quotaId": f"EmbedContentRequestsPer{period}PerProject"}],
    )


MINUTE, DAY = quota("Minute"), quota("Day")
OVERLOADED = api_error(429, "Resource has been exhausted (e.g. check quota).")
OUTAGE = api_error(503, "The model is overloaded.")
BAD_REQUEST = api_error(400, "Request contains an invalid argument.")
BAD_KEY = api_error(
    400, "API key not valid. Please pass a valid API key.", reason="API_KEY_INVALID"
)
REVOKED = api_error(403, "Consumer 'api_key:key-of-project-a' has been suspended.")


class Google:
    """Stands in for every project's client: scripted errors per key, and a log of calls."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.texts: list[str] = []
        self.scripts: dict[str, list[Exception | None]] = {}
        self.always: dict[str, Exception] = {}
        self._lock = threading.Lock()

    def client(self, key: str) -> SimpleNamespace:
        def embed_content(*, model: str, contents: list[str], config: Any) -> SimpleNamespace:
            with self._lock:
                self.calls.append(key)
                script = self.scripts.get(key)
                error = script.pop(0) if script else self.always.get(key)
                if error is None:
                    self.texts.extend(contents)
            if error is not None:
                raise error
            size = config.output_dimensionality
            return SimpleNamespace(
                embeddings=[SimpleNamespace(values=[0.5] * size)] * len(contents)
            )

        return SimpleNamespace(models=SimpleNamespace(embed_content=embed_content))


def build(
    google: Google,
    keys: list[tuple[str, str]],
    clock: Clock,
    *,
    per_minute: int = 0,
    retries: int = 2,
    dimension: int = 4,
) -> GeminiEmbedder:
    manager = GeminiKeyManager(
        [GeminiCredential(name=n, project=p, api_key=f"key-of-{p}") for n, p in keys],
        texts_per_minute=per_minute,
        daily_cooldown_seconds=3600,
        clock=clock,
        sleep=clock.sleep,
    )
    embedder = GeminiEmbedder(
        keys=manager,
        model="test-embedding-model",
        dimension=dimension,
        batch_size=1,
        timeout_seconds=5,
        max_retries=retries,
    )
    embedder._clients = {name: google.client(name) for name, _ in keys}  # type: ignore[misc]
    return embedder


THREE = [("K1", A), ("K2", B), ("K3", C)]


@pytest.fixture
def google() -> Google:
    return Google()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr("app.core.retry.time.sleep", clock.sleep)
    return clock


# 1. Round-robin


def test_requests_take_turns_between_projects(google: Google, clock: Clock) -> None:
    build(google, THREE, clock).embed_documents(["t"] * 7)
    assert google.calls == ["K1", "K2", "K3", "K1", "K2", "K3", "K1"]


def test_each_project_is_paced_on_its_own(google: Google, clock: Clock) -> None:
    build(google, THREE, clock, per_minute=2).embed_documents(["t"] * 6)
    assert clock.slept == [] and Counter(google.calls) == {"K1": 2, "K2": 2, "K3": 2}
    build(google, THREE[:1], clock, per_minute=2).embed_documents(["t"] * 3)
    assert sum(clock.slept) == pytest.approx(61)


# 2. Failover, and 4. cooldown and recovery


@pytest.mark.parametrize(("refusal", "cooldown"), [(MINUTE, 61), (DAY, 3600)])
def test_a_spent_project_is_left_alone_until_its_cooldown_ends(
    google: Google, clock: Clock, refusal: Exception, cooldown: int
) -> None:
    google.scripts["K1"] = [refusal]
    embedder = build(google, THREE[:2], clock)
    assert len(embedder.embed_documents(["t"] * 4)) == 4
    assert google.calls == ["K1", "K2", "K2", "K2", "K2"]  # asked once, then left alone
    assert clock.slept == []  # the other project took over at once

    clock.now += cooldown + 1
    google.calls.clear()
    embedder.embed_documents(["t"] * 4)
    assert Counter(google.calls) == {"K1": 2, "K2": 2}


def test_a_project_still_spent_after_its_cooldown_rests_again(google: Google, clock: Clock) -> None:
    google.always["K1"] = DAY
    embedder = build(google, THREE[:2], clock)
    embedder.embed_documents(["t"] * 3)
    clock.now += 3601
    embedder.embed_documents(["t"] * 3)
    assert Counter(google.calls)["K1"] == 2  # one question per cooldown


def test_a_429_that_names_no_project_quota_does_not_burn_through_the_others(
    google: Google, clock: Clock
) -> None:
    google.scripts["K1"] = [OVERLOADED]
    embedder = build(google, THREE, clock)
    embedder.embed_documents(["t"])
    assert clock.slept == [61.0]  # waited, instead of asking the next project at once
    google.calls.clear()
    embedder.embed_documents(["t"] * 3)
    assert "K1" in google.calls  # and the project was not blamed


# 3. Keys of the same project


def test_keys_of_one_project_share_its_quota(google: Google, clock: Clock) -> None:
    google.scripts["K1"] = [DAY]
    embedder = build(google, [("K1", A), ("K2", A), ("K3", B)], clock)
    embedder.embed_documents(["t"] * 3)
    assert google.calls == ["K1", "K3", "K3", "K3"]  # K2 is project A too


def test_a_second_key_of_a_project_does_not_raise_its_pace(google: Google, clock: Clock) -> None:
    build(google, [("K1", A), ("K2", A)], clock, per_minute=2).embed_documents(["t"] * 3)
    assert sum(clock.slept) == pytest.approx(61)


# 5. Concurrency


def test_concurrent_requests_are_shared_evenly_and_safely(google: Google, clock: Clock) -> None:
    google.scripts["K2"] = [DAY]
    embedder = build(google, THREE, clock)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: embedder.embed_documents(["t"] * 5), range(40)))
    assert all(len(r) == 5 for r in results)
    assert len(google.texts) == 200  # each exactly once
    counts = Counter(google.calls)
    assert counts["K2"] <= 8  # only requests already on their way when it was refused
    assert abs(counts["K1"] - counts["K3"]) <= 16


# 6. Invalid and revoked keys, and bad requests


@pytest.mark.parametrize("error", [BAD_KEY, REVOKED])
def test_a_refused_key_is_set_aside_and_reported(
    google: Google, clock: Clock, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    google.always["K1"] = error
    embedder = build(google, [("K1", A), ("K2", A), ("K3", B)], clock)
    embedder.embed_documents(["t"] * 4)
    assert Counter(google.calls)["K1"] == 1
    assert "K2" in google.calls  # the project's other key still works
    [record] = [r for r in caplog.records if r.getMessage() == "embedding_key_rejected"]
    assert record.levelno == logging.ERROR
    assert record.ctx["key"] == "K1" and record.ctx["project"] == A  # type: ignore[attr-defined]


def test_when_every_key_is_refused_the_job_fails_clearly(google: Google, clock: Clock) -> None:
    google.always = {"K1": REVOKED, "K2": BAD_KEY}
    embedder = build(google, THREE[:2], clock)
    for _ in range(2):
        with pytest.raises(ProviderCredentialRejected):
            embedder.embed_documents(["t"])
    assert google.calls == ["K1", "K2"]


def test_a_bad_request_is_not_sent_to_other_projects(google: Google, clock: Clock) -> None:
    google.always = {"K1": BAD_REQUEST}
    with pytest.raises(ProviderError) as caught:
        build(google, THREE, clock).embed_documents(["t"])
    assert not isinstance(caught.value, ProviderCredentialRejected | TransientProviderError)
    assert google.calls == ["K1"] and clock.slept == []


# 7. Outages


@pytest.mark.parametrize("error", [OUTAGE, httpx.ReadTimeout("slow")])
def test_an_outage_is_retried_with_backoff_and_a_limit(
    google: Google, clock: Clock, error: Exception
) -> None:
    google.always = {"K1": error, "K2": error, "K3": error}
    embedder = build(google, THREE, clock, retries=3)
    with pytest.raises(AppError):
        embedder.embed_documents(["t"])
    assert len(google.calls) == 4 and len(clock.slept) == 3
    google.always = {}
    embedder.embed_documents(["t"] * 3)
    assert set(google.calls[-3:]) == {"K1", "K2", "K3"}  # an outage puts no project aside


# 10. Every project unavailable


def test_when_every_daily_quota_is_spent_nobody_is_asked_again(
    google: Google, clock: Clock
) -> None:
    google.always = {"K1": DAY, "K2": DAY}
    embedder = build(google, THREE[:2], clock)
    for _ in range(3):
        with pytest.raises(ProviderQuotaExhausted):
            embedder.embed_documents(["t"])
    assert google.calls == ["K1", "K2"]


def test_a_minute_limit_is_waited_out_even_if_the_other_projects_are_done_for_the_day(
    google: Google, clock: Clock
) -> None:
    google.scripts["K1"] = [MINUTE]
    google.always = {"K2": DAY}
    assert len(build(google, THREE[:2], clock).embed_documents(["t"])) == 1
    assert google.calls == ["K1", "K2", "K1"] and sum(clock.slept) == pytest.approx(61)


def test_every_project_at_its_minute_limit_gives_up_after_the_retries(
    google: Google, clock: Clock
) -> None:
    google.always = {"K1": MINUTE, "K2": MINUTE}
    with pytest.raises(ProviderBusy):
        build(google, THREE[:2], clock, retries=2).embed_documents(["t"])
    assert len(google.calls) == 6  # both projects, three times, a minute apart


def test_a_question_still_asks_google_when_every_project_is_resting(
    google: Google, clock: Clock
) -> None:
    google.scripts = {"K1": [DAY], "K2": [DAY]}
    embedder = build(google, THREE[:2], clock)
    with pytest.raises(ProviderQuotaExhausted):
        embedder.embed_documents(["t"])
    clock.now += 5
    assert len(embedder.embed_query("how much leave?")) == 4  # the quota was reset meanwhile
    assert clock.slept == []
    embedder.embed_documents(["t"])  # and documents carry on with that project


# Settings and secrets


def settings_from(tmp_path: Path, env_file: str) -> Settings:
    path = tmp_path / ".env"
    path.write_text(env_file, encoding="utf-8")
    return Settings(_env_file=path)  # type: ignore[call-arg]


BASE_ENV = (
    "DATABASE_URL=postgresql://x\nGEMINI_MODEL=m\nGEMINI_EMBEDDING_MODEL=e\nEMBEDDING_DIM=8\n"
)


def test_numbered_keys_are_read_from_the_env_file_and_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY_10", "key-ten-from-env")
    monkeypatch.setenv("GEMINI_PROJECT_10", C)
    monkeypatch.setenv("GEMINI_PROJECT_2", "renamed-by-env")
    settings = settings_from(
        tmp_path,
        BASE_ENV + f"GEMINI_API_KEY_2=key-two\nGEMINI_PROJECT_2={B}\n"
        f"GEMINI_API_KEY_1=key-one\nGEMINI_PROJECT_1={A}\nGEMINI_API_KEY_3=\n",
    )
    found = [(c.name, c.project, c.api_key) for c in gemini_credentials(settings)]
    assert found == [
        ("GEMINI_API_KEY_1", A, "key-one"),
        ("GEMINI_API_KEY_2", "renamed-by-env", "key-two"),
        ("GEMINI_API_KEY_10", C, "key-ten-from-env"),
    ]
    assert settings.gemini_api_key is not None  # chat uses the first one
    assert settings.gemini_api_key.get_secret_value() == "key-one"
    assert isinstance(build_embedder(settings), GeminiEmbedder)


def test_ten_keys_need_no_project_names_and_empty_slots_are_skipped(tmp_path: Path) -> None:
    lines = [f"GEMINI_API_KEY_{n}={'' if n == 4 else f'key-{n}'}\n" for n in range(1, 11)]
    credentials = gemini_credentials(settings_from(tmp_path, BASE_ENV + "".join(lines)))
    assert [c.api_key for c in credentials] == [f"key-{n}" for n in range(1, 11) if n != 4]
    assert len({c.project for c in credentials}) == 9  # each its own project


def test_a_single_key_works_as_before() -> None:
    [credential] = gemini_credentials(make_settings())
    assert credential.name == "GEMINI_API_KEY"


def test_a_key_pasted_into_two_slots_is_used_once_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    slots = ["key-one", "key-two", "key-one", " key-two ", "   ", "key-six"]
    lines = [f'GEMINI_API_KEY_{n}="{key}"\n' for n, key in enumerate(slots, start=1)]
    settings = settings_from(tmp_path, BASE_ENV + "".join(lines))
    used = {c.name: c.api_key for c in gemini_credentials(settings)}
    assert used == {
        "GEMINI_API_KEY_1": "key-one",
        "GEMINI_API_KEY_2": "key-two",
        "GEMINI_API_KEY_6": "key-six",
    }
    warnings = [r.ctx for r in caplog.records if r.getMessage() == "gemini_key_repeated"]  # type: ignore[attr-defined]
    assert warnings == [
        {"ignored": "GEMINI_API_KEY_3", "same_as": "GEMINI_API_KEY_1"},
        {"ignored": "GEMINI_API_KEY_4", "same_as": "GEMINI_API_KEY_2"},
    ]
    assert isinstance(build_embedder(settings), GeminiEmbedder)  # the app starts


def test_startup_errors_never_show_keys(tmp_path: Path) -> None:
    with pytest.raises(ValidationError) as caught:
        settings_from(tmp_path, "GEMINI_API_KEY_1=secret-one\nGEMINI_API_KEY=secret-two\n")
    assert "secret-" not in str(caught.value)


def test_logs_name_the_project_and_never_the_key(
    google: Google, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    settings = make_settings(
        gemini_project_keys=[{"number": 1, "api_key": "key-of-project-a", "project": A}]
    )
    assert "key-of-project-a" not in repr(gemini_credentials(settings)) + repr(settings)
    google.scripts = {"K1": [REVOKED], "K2": [DAY], "K3": [OUTAGE]}
    build(google, THREE, clock).embed_documents(["t"] * 2)
    lines = [JsonFormatter().format(r) for r in caplog.records if r.name == "app.embedding"]
    events = Counter(json.loads(line)["message"] for line in lines)
    assert events == {
        "embedding_key_rejected": 1,
        "embedding_project_cooldown": 1,
        "embedding_request_failed": 1,
        "embedding_request": 2,
    }
    assert all("key-of-" not in line for line in lines)
    done = json.loads(lines[-1])
    assert done["project"] == C and done["project_requests"] == 3 and done["project_failed"] == 1


# 8 and 9. Ingestion: partial failures, and resuming after a restart


@pytest.fixture
def clean(engine: Engine) -> Iterator[Engine]:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, outbox, outbox_consumed CASCADE"))
    yield engine


def test_a_document_survives_failover_a_spent_day_and_a_restart(
    clean: Engine, google: Google, clock: Clock, tmp_path: Path
) -> None:
    def start() -> Any:  # a new process: nothing is remembered except the database and files
        embedder = build(google, THREE[:2], clock, dimension=DIM)
        return build_app(
            tmp_path,
            embedder=embedder,
            embedding_batch_size=1,
            chunk_size_chars=100,
            chunk_overlap_chars=0,
        )

    app = start()
    google.scripts = {"K1": [None, DAY], "K2": [None, None, OUTAGE, None, DAY]}
    pdf = make_pdf(LEAVE_POLICY, tmp_path / "rules.pdf").read_bytes()
    created = upload(TestClient(app), pdf)
    app.state.container.worker.run_once()
    with clean.connect() as conn:
        paused = conn.execute(text("SELECT * FROM jobs")).one()
    assert paused.status == "queued" and paused.available_at is not None
    assert paused.progress_done == len(google.texts) == 4 < paused.progress_total

    app = start()
    with clean.begin() as conn:
        conn.execute(text("UPDATE jobs SET available_at = now()"))
    app.state.container.worker.run_once()
    document = TestClient(app).get(f"{API}/documents/{created['id']}").json()
    assert document["status"] == "ready"
    assert len(google.texts) == len(set(google.texts)) == paused.progress_total  # none twice
