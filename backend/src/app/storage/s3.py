"""FileStorage on any S3-compatible object store (AWS S3, Cloudflare R2, Backblaze B2, MinIO).

- Uploads stream in 8 MB parts above 8 MB, so a large PDF never sits whole in memory. If a
  multipart upload fails, the transfer manager aborts it; parts left by a process killed
  mid-upload are removed only by the bucket's lifecycle rule (see DEPLOY.md).
- Every call has connect and read timeouts and bounded retries (botocore "standard" mode:
  throttling, 5xx and connection errors, with backoff).
- Failures become StorageUnavailable carrying the provider's error code or the kind of network
  error. Provider messages are not passed on: error responses can echo the access key id or
  the string that was signed.
"""

import logging
import os
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO, Literal

import boto3
from boto3.exceptions import S3TransferFailedError, S3UploadFailedError
from boto3.s3.transfer import TransferConfig
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.errors import StorageUnavailable
from app.storage.ports import StoredObject, check_key, owner_folder

logger = logging.getLogger("app.storage")

_MISSING = {"NoSuchKey", "404", "NotFound"}
PART_SIZE = 8 * 1024 * 1024  # above every provider's 5 MB minimum; 10,000 parts = 80 GB
_TRANSFER = TransferConfig(
    multipart_threshold=PART_SIZE, multipart_chunksize=PART_SIZE, max_concurrency=4
)

AddressingStyle = Literal["auto", "path", "virtual"]
ChecksumMode = Literal["when_supported", "when_required"]


def client_config(
    *,
    addressing_style: AddressingStyle,
    checksums: ChecksumMode,
    connect_timeout: float,
    read_timeout: float,
    max_attempts: int,
    signed: bool = True,
) -> Config:
    return Config(
        connect_timeout=connect_timeout,
        read_timeout=read_timeout,
        # Total tries including the first (botocore's "max_attempts" would count only retries).
        retries={"total_max_attempts": max_attempts, "mode": "standard"},
        s3={"addressing_style": addressing_style},
        # Newer botocore sends CRC checksums on every upload by default; some S3-compatible
        # stores reject them. "when_required" sends them only where the API demands one.
        request_checksum_calculation=checksums,
        response_checksum_validation=checksums,
        signature_version=None if signed else UNSIGNED,
    )


class S3FileStorage:
    def __init__(
        self,
        *,
        bucket: str,
        prefix: str = "",
        endpoint_url: str | None = None,
        region: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        addressing_style: AddressingStyle = "auto",
        checksums: ChecksumMode = "when_supported",
        connect_timeout: float = 5.0,
        read_timeout: float = 60.0,
        max_attempts: int = 5,
        client: Any | None = None,
        anonymous_client: Any | None = None,
    ) -> None:
        self._bucket = bucket
        self._prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        settings = {
            "addressing_style": addressing_style,
            "checksums": checksums,
            "connect_timeout": connect_timeout,
            "read_timeout": read_timeout,
            "max_attempts": max_attempts,
        }
        self._client = client or boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=client_config(**settings),  # type: ignore[arg-type]
        )
        # Sends requests with no credentials, to check that nothing is publicly readable.
        self._anonymous = anonymous_client or boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            config=client_config(**settings, signed=False),  # type: ignore[arg-type]
        )

    @property
    def client(self) -> Any:
        return self._client

    def _object(self, key: str) -> str:
        return self._prefix + check_key(key)

    def _call[T](self, operation: str, key: str, call: Callable[[], T]) -> T:
        try:
            return call()
        except ClientError as exc:
            code = _code(exc)
            if code in _MISSING:
                raise FileNotFoundError(key) from None
            raise self._unavailable(operation, key, code) from None
        except (S3UploadFailedError, S3TransferFailedError) as exc:
            inner = exc.__context__
            code = _code(inner) if isinstance(inner, ClientError) else "transfer_failed"
            if code in _MISSING:
                raise FileNotFoundError(key) from None
            raise self._unavailable(operation, key, code) from None
        except BotoCoreError as exc:  # timeouts, refused connections, missing credentials
            raise self._unavailable(operation, key, type(exc).__name__) from None

    def _unavailable(self, operation: str, key: str, reason: str) -> StorageUnavailable:
        logger.warning(
            "storage_error", extra={"ctx": {"operation": operation, "key": key, "reason": reason}}
        )
        return StorageUnavailable(operation=operation, reason=reason)

    def save(self, *, owner_id: str, document_id: str, stream: BinaryIO) -> str:
        key = f"{owner_folder(owner_id)}/{document_id}.pdf"
        self._call(
            "upload",
            key,
            lambda: self._client.upload_fileobj(
                stream, self._bucket, self._object(key), Config=_TRANSFER
            ),
        )
        return key

    @contextmanager
    def open_local(self, key: str) -> Iterator[Path]:
        handle, name = tempfile.mkstemp(suffix=".pdf", prefix="s3-")
        path = Path(name)
        try:
            with os.fdopen(handle, "wb") as out:
                self._call(
                    "download",
                    key,
                    lambda: self._client.download_fileobj(
                        self._bucket, self._object(key), out, Config=_TRANSFER
                    ),
                )
            yield path
        finally:
            path.unlink(missing_ok=True)

    def delete(self, key: str) -> None:
        # S3 answers a delete of a missing key with success, so repeating it is harmless.
        self._call(
            "delete",
            key,
            lambda: self._client.delete_object(Bucket=self._bucket, Key=self._object(key)),
        )

    def write_bytes(self, key: str, data: bytes) -> None:
        self._call(
            "write",
            key,
            lambda: self._client.put_object(Bucket=self._bucket, Key=self._object(key), Body=data),
        )

    def read_bytes(self, key: str) -> bytes:
        def read() -> bytes:
            response = self._client.get_object(Bucket=self._bucket, Key=self._object(key))
            body: bytes = response["Body"].read()
            return body

        return self._call("read", key, read)

    def list_keys(self, prefix: str = "") -> Iterator[StoredObject]:
        full = self._prefix + prefix
        pages = self._client.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix=full
        )
        iterator = iter(pages)
        while True:
            page = self._call("list", prefix or "/", lambda: next(iterator, None))
            if page is None:
                return
            for item in page.get("Contents", []):
                key = item["Key"][len(self._prefix) :]
                yield StoredObject(key=key, modified=item["LastModified"])

    def delete_prefix(self, prefix: str) -> None:
        if not prefix.endswith("/"):
            raise ValueError("A prefix must name a folder and end with '/'.")
        folder = self._object(prefix.rstrip("/")) + "/"
        pages = self._client.get_paginator("list_objects_v2").paginate(
            Bucket=self._bucket, Prefix=folder
        )
        iterator = iter(pages)
        while (page := self._call("list", prefix, lambda: next(iterator, None))) is not None:
            keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            if not keys:  # at most 1,000 per page, which is also the delete_objects limit
                continue
            response = self._call(
                "delete",
                prefix,
                lambda keys=keys: self._client.delete_objects(  # type: ignore[misc]
                    Bucket=self._bucket, Delete={"Objects": keys, "Quiet": True}
                ),
            )
            if response.get("Errors"):  # a partial failure is still a failure
                codes = sorted({str(e.get("Code", "")) for e in response["Errors"]})
                raise self._unavailable("delete", prefix, ",".join(codes))

    def check(self) -> "StorageCheck":
        """Write, read and delete a probe object, and try to read it with no credentials."""
        key = "healthcheck/probe.txt"
        self.write_bytes(key, b"probe")
        try:
            readable = self.read_bytes(key) == b"probe"
            public = self.anonymous_read_allowed(key)
        finally:
            self.delete(key)
        return StorageCheck(read_write=readable, publicly_readable=public)

    def anonymous_read_allowed(self, key: str) -> bool | None:
        """True if an unsigned request can read the object, False if it is refused, None if the
        answer could not be got (the store did not respond)."""
        try:
            self._anonymous.get_object(Bucket=self._bucket, Key=self._object(key))
        except ClientError as exc:
            # Only an authorisation refusal proves the bucket is private; a 5xx, a 404 or a
            # throttle says nothing either way.
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            return False if status in (401, 403) else None
        except BotoCoreError:
            return None
        return True


class StorageCheck:
    def __init__(self, *, read_write: bool, publicly_readable: bool | None) -> None:
        self.read_write = read_write
        self.publicly_readable = publicly_readable

    @property
    def ok(self) -> bool:
        return self.read_write and self.publicly_readable is False


def _code(exc: ClientError) -> str:
    return str(
        exc.response.get("Error", {}).get("Code", "")
        or exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode", "unknown")
    )
