"""FileStorage on any S3-compatible object store (AWS S3, Cloudflare R2, Backblaze B2, MinIO).

Uploads stream in parts (multipart above 8 MB), so a large PDF never sits whole in memory.
"""

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.config import Config
from botocore.exceptions import ClientError

from app.storage.ports import check_key, owner_folder

_MISSING = {"NoSuchKey", "404", "NotFound"}
_TRANSFER = TransferConfig(multipart_threshold=8 * 1024 * 1024, multipart_chunksize=8 * 1024 * 1024)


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
        client: Any | None = None,
    ) -> None:
        self._bucket = bucket
        self._prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""
        self._client = client or boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=Config(retries={"max_attempts": 5, "mode": "standard"}),
        )

    def _object(self, key: str) -> str:
        return self._prefix + check_key(key)

    def save(self, *, owner_id: str, document_id: str, stream: BinaryIO) -> str:
        key = f"{owner_folder(owner_id)}/{document_id}.pdf"
        self._client.upload_fileobj(stream, self._bucket, self._object(key), Config=_TRANSFER)
        return key

    @contextmanager
    def open_local(self, key: str) -> Iterator[Path]:
        handle, name = tempfile.mkstemp(suffix=".pdf", prefix="s3-")
        path = Path(name)
        try:
            with os.fdopen(handle, "wb") as out:
                try:
                    self._client.download_fileobj(
                        self._bucket, self._object(key), out, Config=_TRANSFER
                    )
                except ClientError as exc:
                    raise _not_found(exc, key) from exc
            yield path
        finally:
            path.unlink(missing_ok=True)

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=self._object(key))

    def write_bytes(self, key: str, data: bytes) -> None:
        self._client.put_object(Bucket=self._bucket, Key=self._object(key), Body=data)

    def read_bytes(self, key: str) -> bytes:
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=self._object(key))
        except ClientError as exc:
            raise _not_found(exc, key) from exc
        body: bytes = response["Body"].read()
        return body

    def delete_prefix(self, prefix: str) -> None:
        if not prefix.endswith("/"):
            raise ValueError("A prefix must name a folder and end with '/'.")
        full = self._object(prefix.rstrip("/")) + "/"
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=full):
            keys = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            if keys:  # at most 1,000 per page, which is also the delete_objects limit
                self._client.delete_objects(Bucket=self._bucket, Delete={"Objects": keys})


def _not_found(exc: ClientError, key: str) -> Exception:
    code = str(exc.response.get("Error", {}).get("Code", ""))
    return FileNotFoundError(key) if code in _MISSING else exc
