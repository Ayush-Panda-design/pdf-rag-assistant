"""FileStorage on Google Cloud Storage, through Google's own client library.

- Authentication is Application Default Credentials: the attached service account on Cloud Run
  or GKE (no key to store), otherwise a service-account key file (GCS_CREDENTIALS_FILE, or the
  library's own GOOGLE_APPLICATION_CREDENTIALS).
- Uploads above 8 MB are resumable uploads in 8 MB pieces; a piece that fails is sent again in
  the same session. A session cut off by a killed process creates no object and expires on
  Google's side. Every call has a timeout, and every call is retried on throttling, 5xx and
  connection errors until GCS_RETRY_SECONDS have passed. Uploads are retried too: the same key
  always gets the same bytes, so repeating one is safe.
- Downloads are verified against the object's CRC32C/MD5 checksum.
- Failures become StorageUnavailable carrying the exception class or HTTP status, never the
  provider's message; a missing object is FileNotFoundError; deleting one is not an error.
- Soft delete (on by default for new buckets) keeps every deleted or overwritten object
  recoverable, and billed, for its retention period. The app cannot purge those; set the
  bucket's retention as DEPLOY.md describes. `check()` reports it when it may read the bucket.
"""

import logging
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO

import requests
from google.api_core import exceptions as api
from google.api_core.retry import Retry
from google.auth import exceptions as auth_errors
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage
from google.cloud.storage import exceptions as media
from google.cloud.storage.retry import DEFAULT_RETRY
from google.oauth2 import service_account

from app.core.errors import StorageUnavailable
from app.storage.ports import StorageCheck, StoredObject, check_key, owner_folder

logger = logging.getLogger("app.storage")

PART_SIZE = 8 * 1024 * 1024  # resumable upload piece; must be a multiple of 256 KB


def _no_credentials() -> Any:
    return AnonymousCredentials()  # type: ignore[no-untyped-call]  # google-auth has no hints


def _key_file(path: str) -> Any:
    return service_account.Credentials.from_service_account_file(path)  # type: ignore[no-untyped-call]


_UNAVAILABLE = (
    api.GoogleAPICallError,  # Forbidden, TooManyRequests, ServiceUnavailable, ...
    api.RetryError,  # gave up retrying within the time allowed
    auth_errors.GoogleAuthError,  # no credentials, a refused token refresh
    requests.exceptions.RequestException,  # connection refused, timeouts
    media.InvalidResponse,
    media.DataCorruption,  # the download did not match its checksum
)


class GcsFileStorage:
    def __init__(
        self,
        *,
        bucket: str,
        prefix: str = "",
        project: str | None = None,
        credentials_file: str | None = None,
        endpoint_url: str | None = None,
        anonymous: bool = False,
        connect_timeout: float = 5.0,
        read_timeout: float = 60.0,
        retry_seconds: float = 120.0,
        client: Any | None = None,
        anonymous_client: Any | None = None,
    ) -> None:
        self._prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        self._timeout = (connect_timeout, read_timeout)
        self._retry: Retry = DEFAULT_RETRY.with_timeout(retry_seconds)
        options = {"api_endpoint": endpoint_url} if endpoint_url else None
        if client is None:
            credentials: Any = None
            if anonymous:  # an emulator, which takes no credentials
                credentials = _no_credentials()
            elif credentials_file:
                credentials = _key_file(credentials_file)
            client = storage.Client(
                project=project or ("emulator" if anonymous else None),
                credentials=credentials,
                client_options=options,
            )
        self._client = client
        self._bucket = client.bucket(bucket)
        # Sends requests with no credentials, to check that nothing is publicly readable.
        self._anonymous = anonymous_client or storage.Client.create_anonymous_client()
        if endpoint_url and anonymous_client is None:
            self._anonymous = storage.Client(
                project="anonymous",
                credentials=_no_credentials(),
                client_options={"api_endpoint": endpoint_url},
            )

    @property
    def client(self) -> Any:
        return self._client

    def _name(self, key: str) -> str:
        return self._prefix + check_key(key)

    def _blob(self, key: str) -> Any:
        return self._bucket.blob(self._name(key), chunk_size=PART_SIZE)

    def _call[T](self, operation: str, key: str, call: Callable[[], T]) -> T:
        try:
            return call()
        except api.NotFound:
            raise FileNotFoundError(key) from None
        except _UNAVAILABLE as exc:
            reason = type(exc).__name__
            code = getattr(exc, "code", None)
            if isinstance(code, int):
                reason = f"{reason} {code}"
            logger.warning(
                "storage_error",
                extra={"ctx": {"operation": operation, "key": key, "reason": reason}},
            )
            raise StorageUnavailable(operation=operation, reason=reason) from None

    def save(self, *, owner_id: str, document_id: str, stream: BinaryIO) -> str:
        key = f"{owner_folder(owner_id)}/{document_id}.pdf"
        blob = self._blob(key)
        self._call(
            "upload",
            key,
            lambda: blob.upload_from_file(
                stream,
                content_type="application/pdf",
                timeout=self._timeout,
                retry=self._retry,
            ),
        )
        return key

    @contextmanager
    def open_local(self, key: str) -> Iterator[Path]:
        handle, name = tempfile.mkstemp(suffix=".pdf", prefix="gcs-")
        path = Path(name)
        blob = self._blob(key)
        try:
            with os.fdopen(handle, "wb") as out:
                self._call(
                    "download",
                    key,
                    lambda: blob.download_to_file(out, timeout=self._timeout, retry=self._retry),
                )
            yield path
        finally:
            path.unlink(missing_ok=True)

    def delete(self, key: str) -> None:
        blob = self._blob(key)
        try:
            self._call("delete", key, lambda: blob.delete(timeout=self._timeout, retry=self._retry))
        except FileNotFoundError:
            return  # already gone: deleting is safe to repeat

    def write_bytes(self, key: str, data: bytes) -> None:
        blob = self._blob(key)
        self._call(
            "write",
            key,
            lambda: blob.upload_from_string(
                data,
                content_type="application/json",
                timeout=self._timeout,
                retry=self._retry,
            ),
        )

    def read_bytes(self, key: str) -> bytes:
        blob = self._blob(key)
        data: bytes = self._call(
            "read", key, lambda: blob.download_as_bytes(timeout=self._timeout, retry=self._retry)
        )
        return data

    def list_keys(self, prefix: str = "") -> Iterator[StoredObject]:
        pages = self._client.list_blobs(
            self._bucket,
            prefix=self._prefix + prefix,
            timeout=self._timeout,
            retry=self._retry,
        ).pages
        iterator = iter(pages)
        while (page := self._call("list", prefix or "/", lambda: next(iterator, None))) is not None:
            for blob in page:
                yield StoredObject(key=blob.name[len(self._prefix) :], modified=blob.updated)

    def delete_prefix(self, prefix: str) -> None:
        if not prefix.endswith("/"):
            raise ValueError("A prefix must name a folder and end with '/'.")
        check_key(prefix.rstrip("/"))
        # GCS has no folder delete. A job folder holds a few objects, so delete one by one
        # (each safe to repeat) rather than in a batch, whose partial failures are opaque.
        for item in list(self.list_keys(prefix)):
            self.delete(item.key)

    def check(self) -> StorageCheck:
        """Write, read and delete a probe object, try to read it with no credentials, and
        report the soft-delete retention if the credentials may read the bucket's settings."""
        key = "healthcheck/probe.txt"
        self.write_bytes(key, b"probe")
        try:
            readable = self.read_bytes(key) == b"probe"
            public = self.anonymous_read_allowed(key)
        finally:
            self.delete(key)
        return StorageCheck(
            read_write=readable, publicly_readable=public, soft_delete_days=self.soft_delete_days()
        )

    def anonymous_read_allowed(self, key: str) -> bool | None:
        try:
            self._anonymous.bucket(self._bucket.name).blob(self._name(key)).download_as_bytes(
                timeout=self._timeout, retry=None
            )
        except (api.Unauthorized, api.Forbidden):
            return False  # only an authorisation refusal proves the bucket is private
        except _UNAVAILABLE:
            return None
        except api.NotFound:
            return None
        return True

    def soft_delete_days(self) -> float | None:
        """None if the bucket's settings cannot be read (the least-privilege role cannot)."""
        try:
            self._bucket.reload(timeout=self._timeout, retry=self._retry)
        except (*_UNAVAILABLE, api.NotFound):
            return None
        policy = getattr(self._bucket, "soft_delete_policy", None)
        seconds = getattr(policy, "retention_duration_seconds", None) if policy else None
        return None if seconds is None else int(seconds) / 86400
