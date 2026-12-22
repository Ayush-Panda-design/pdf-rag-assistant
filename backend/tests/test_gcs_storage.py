"""Google Cloud Storage specifics the shared contract (test_storage.py) does not cover: how
failures are reported, retries, a crash partway through an upload, the privacy check and the
soft-delete report. Fakes stand in for Google's client where the emulator cannot act out the
case (refusals, outages, bucket settings); the rest runs against the emulator."""

import io
import json
import logging
import os
from collections.abc import Callable
from typing import Any

import pytest
import requests
from google.api_core import exceptions as api
from google.auth import exceptions as auth_errors
from google.cloud.storage.retry import DEFAULT_RETRY

from app.container import build_storage, check_storage_on_start
from app.core.errors import StorageUnavailable
from app.core.logging import JsonFormatter
from app.storage.gcs import PART_SIZE, GcsFileStorage
from tests.conftest import make_settings
from tests.gcs_server import gcs_endpoint

PRIVATE = api.Forbidden("no")  # what a private bucket answers a request without credentials
SECRET_TEXT = "token ya29.SECRET-ACCESS-TOKEN for sa@project.iam.gserviceaccount.com"


class FakeBlob:
    def __init__(self, bucket: "FakeBucket", name: str) -> None:
        self.bucket = bucket
        self.name = name

    def _act(self, method: str, **kwargs: Any) -> Any:
        self.bucket.calls.append((method, kwargs))
        if self.bucket.error is not None:
            raise self.bucket.error
        return b"probe"

    def upload_from_file(self, stream: Any, **kwargs: Any) -> None:
        self._act("upload_from_file", **kwargs)

    def upload_from_string(self, data: bytes, **kwargs: Any) -> None:
        self._act("upload_from_string", **kwargs)

    def download_as_bytes(self, **kwargs: Any) -> bytes:
        result: bytes = self._act("download_as_bytes", **kwargs)
        return result

    def download_to_file(self, out: Any, **kwargs: Any) -> None:
        self._act("download_to_file", **kwargs)

    def delete(self, **kwargs: Any) -> None:
        self._act("delete", **kwargs)


class SoftDelete:
    def __init__(self, seconds: int | None) -> None:
        self.retention_duration_seconds = seconds


class FakeBucket:
    def __init__(
        self,
        error: Exception | None = None,
        soft_delete_seconds: int | None = 604800,
        reload_error: Exception | None = None,
    ) -> None:
        self.name = "bucket"
        self.error = error
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.soft_delete_policy = SoftDelete(soft_delete_seconds)
        self.reload_error = reload_error

    def blob(self, name: str, chunk_size: int | None = None) -> FakeBlob:
        return FakeBlob(self, name)

    def reload(self, **kwargs: Any) -> None:
        if self.reload_error is not None:
            raise self.reload_error


class FakeClient:
    def __init__(self, bucket: FakeBucket) -> None:
        self._bucket = bucket

    def bucket(self, name: str) -> FakeBucket:
        return self._bucket


def fake_store(
    error: Exception | None = None,
    *,
    anonymous_error: Exception | None = PRIVATE,
    **bucket: Any,
) -> tuple[GcsFileStorage, FakeBucket]:
    store_bucket = FakeBucket(error, **bucket)
    store = GcsFileStorage(
        bucket="bucket",
        client=FakeClient(store_bucket),
        anonymous_client=FakeClient(FakeBucket(anonymous_error)),
    )
    return store, store_bucket


OPERATIONS: dict[str, Callable[[GcsFileStorage], object]] = {
    "upload": lambda s: s.save(owner_id="o", document_id="d", stream=io.BytesIO(b"x")),
    "write": lambda s: s.write_bytes("jobs/j/1/extract.json", b"{}"),
    "read": lambda s: s.read_bytes("jobs/j/1/extract.json"),
    "delete": lambda s: s.delete("o/d.pdf"),
}


@pytest.mark.parametrize("operation", sorted(OPERATIONS))
@pytest.mark.parametrize(
    "error",
    [
        api.Forbidden(SECRET_TEXT),
        api.ServiceUnavailable(SECRET_TEXT),
        api.RetryError(SECRET_TEXT, cause=None),
        requests.exceptions.ConnectionError(SECRET_TEXT),
        auth_errors.RefreshError(SECRET_TEXT),
    ],
    ids=["forbidden", "unavailable", "gave-up", "connection", "credentials"],
)
def test_failures_become_storage_unavailable_without_the_provider_text(
    operation: str, error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    store, _ = fake_store(error)
    with caplog.at_level(logging.WARNING), pytest.raises(StorageUnavailable) as raised:
        OPERATIONS[operation](store)
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
    shown = str(raised.value) + json.dumps(raised.value.message)
    logged = "".join(JsonFormatter().format(r) for r in caplog.records)
    for text in (shown, logged):
        assert "SECRET" not in text and "iam.gserviceaccount" not in text
    assert type(error).__name__ in str(raised.value)


def test_an_http_failure_reports_its_status() -> None:
    store, _ = fake_store(api.Forbidden("x"))
    with pytest.raises(StorageUnavailable, match="Forbidden 403"):
        store.read_bytes("jobs/j/1/extract.json")


def test_a_missing_object_is_file_not_found_and_deleting_it_is_fine() -> None:
    store, _ = fake_store(api.NotFound("x"))
    with pytest.raises(FileNotFoundError):
        store.read_bytes("jobs/j/1/extract.json")
    with pytest.raises(FileNotFoundError), store.open_local("o/d.pdf"):
        pass
    store.delete("o/d.pdf")


@pytest.mark.parametrize("operation", sorted(OPERATIONS))
def test_every_call_has_a_timeout_and_an_explicit_retry_policy(operation: str) -> None:
    """Google's library does not retry an upload unless told to. Ours are safe to repeat: the
    same key always gets the same bytes."""
    store = GcsFileStorage(
        bucket="bucket",
        client=FakeClient(bucket := FakeBucket()),
        anonymous_client=FakeClient(FakeBucket()),
        connect_timeout=3,
        read_timeout=30,
        retry_seconds=45,
    )
    OPERATIONS[operation](store)
    (_, kwargs) = bucket.calls[-1]
    assert kwargs["timeout"] == (3, 30)
    retry = kwargs["retry"]
    assert retry is not None and retry.timeout == 45
    for transient in (api.ServiceUnavailable("x"), api.TooManyRequests("x")):
        assert retry._predicate(transient)
    assert not retry._predicate(api.Forbidden("x"))
    assert DEFAULT_RETRY.timeout != 45  # the default was not changed in place


def test_upload_pieces_fit_resumable_uploads() -> None:
    assert PART_SIZE % (256 * 1024) == 0


def test_soft_delete_is_reported_in_days() -> None:
    store, _ = fake_store(soft_delete_seconds=7 * 86400)
    result = store.check()
    assert result.ok and result.soft_delete_days == 7
    assert fake_store(soft_delete_seconds=0)[0].check().soft_delete_days == 0


def test_soft_delete_is_unknown_when_the_bucket_settings_cannot_be_read() -> None:
    store, _ = fake_store(reload_error=api.Forbidden("storage.buckets.get"))
    assert store.check().soft_delete_days is None


@pytest.mark.parametrize(
    ("anonymous_error", "public"),
    [(api.Forbidden("x"), False), (api.Unauthorized("x"), False), (None, True)],
)
def test_privacy_is_judged_by_an_anonymous_read(
    anonymous_error: Exception | None, public: bool
) -> None:
    store, _ = fake_store(anonymous_error=anonymous_error)
    assert store.check().publicly_readable is public


def test_an_anonymous_read_that_gets_no_answer_is_unknown() -> None:
    store, _ = fake_store(anonymous_error=api.ServiceUnavailable("x"))
    assert store.check().publicly_readable is None


def production(**overrides: object) -> Any:
    return make_settings(
        environment="production",
        auth_mode="session",
        cookie_secure=True,
        storage_backend="gcs",
        gcs_bucket="bucket",
        **overrides,
    )


def test_production_refuses_to_start_on_a_public_gcs_bucket() -> None:
    store, _ = fake_store(anonymous_error=None)
    with pytest.raises(RuntimeError, match="publicly readable"):
        check_storage_on_start(production(), store)
    check_storage_on_start(production(storage_require_private=False), store)


def test_production_warns_when_soft_delete_keeps_deleted_files(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store, _ = fake_store(soft_delete_seconds=7 * 86400)
    with caplog.at_level(logging.WARNING):
        check_storage_on_start(production(), store)
    assert "storage_soft_delete_on" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        check_storage_on_start(production(), fake_store(soft_delete_seconds=0)[0])
    assert "storage_soft_delete_on" not in caplog.text


def test_gcs_settings() -> None:
    with pytest.raises(ValueError, match="GCS_BUCKET"):
        make_settings(storage_backend="gcs")
    with pytest.raises(ValueError, match="emulator only"):
        production(gcs_anonymous=True)
    with pytest.raises(ValueError, match="emulator only"):
        production(gcs_endpoint_url="http://localhost:4443")
    assert make_settings(s3_require_private=False).storage_require_private is False


def test_the_factory_builds_gcs_from_settings() -> None:
    settings = make_settings(
        storage_backend="gcs",
        gcs_bucket="b",
        gcs_endpoint_url="http://localhost:1",
        gcs_anonymous=True,
        gcs_prefix="evidrion",
    )
    store = build_storage(settings)
    assert isinstance(store, GcsFileStorage)
    assert store._name("o/d.pdf") == "evidrion/o/d.pdf"


# --- against the emulator ---------------------------------------------------------------------


def emulator_store() -> GcsFileStorage:
    endpoint = gcs_endpoint()
    return GcsFileStorage(bucket=endpoint.new_bucket(), endpoint_url=endpoint.url, anonymous=True)


class BreaksAfter(io.BytesIO):
    """A seekable upload (as the API's spooled temporary file is) whose reads fail past a
    point, as when the uploading process dies partway through."""

    def __init__(self, data: bytes, limit: int) -> None:
        super().__init__(data)
        self._limit = limit

    def read(self, size: int | None = -1) -> bytes:
        if self.tell() + (size if size and size > 0 else len(self.getbuffer())) > self._limit:
            raise OSError("the uploader stopped")
        return super().read(size)


def test_an_upload_cut_off_partway_leaves_no_object() -> None:
    """Resumable upload: the object exists only once the last piece arrives."""
    store = emulator_store()
    data = os.urandom(3 * PART_SIZE)
    with pytest.raises(OSError):
        store.save(
            owner_id="o",
            document_id="cut",
            stream=BreaksAfter(data, 2 * PART_SIZE + 1000),
        )
    assert list(store.list_keys()) == []
    # The same stream with no break is stored whole, so the break above came mid-upload.
    key = store.save(owner_id="o", document_id="whole", stream=io.BytesIO(data))
    assert [o.key for o in store.list_keys()] == [key]


def test_writing_the_same_key_again_replaces_it() -> None:
    """Retrying a failed document writes its PDF to the same key: an overwrite, not an error."""
    store = emulator_store()
    first = store.save(owner_id="o", document_id="d", stream=io.BytesIO(b"%PDF-1 a"))
    again = store.save(owner_id="o", document_id="d", stream=io.BytesIO(b"%PDF-1 a"))
    assert first == again
    assert [o.key for o in store.list_keys()] == [first]


def test_the_cli_check_reports_privacy_and_soft_delete() -> None:
    from app.cli import run

    out = io.StringIO()
    store, _ = fake_store(soft_delete_seconds=7 * 86400)
    assert run(["storage", "check"], session=None, out=out, storage=store) == 0  # type: ignore[arg-type]
    assert "anonymous read: private" in out.getvalue()
    assert "soft delete: 7 days (deleted files stay recoverable and billed)" in out.getvalue()

    out = io.StringIO()
    store, _ = fake_store(api.Forbidden(SECRET_TEXT))
    assert run(["storage", "check"], session=None, out=out, storage=store) == 1  # type: ignore[arg-type]
    assert out.getvalue() == "FAILED: write: Forbidden 403\n"
