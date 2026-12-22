"""One contract for file storage, run against local disk, an S3-compatible store and Google
Cloud Storage (an emulator; skipped locally without one, see tests/gcs_server.py)."""

import io
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.storage.gcs import GcsFileStorage
from app.storage.local import LocalFileStorage
from app.storage.ports import FileStorage
from app.storage.s3 import S3FileStorage
from tests.gcs_server import GcsEndpoint, gcs_endpoint
from tests.s3_server import S3Endpoint, s3_server


@pytest.fixture(scope="module")
def s3() -> Iterator[S3Endpoint]:
    with s3_server() as endpoint:
        yield endpoint


@pytest.fixture(scope="module")
def gcs() -> GcsEndpoint:
    return gcs_endpoint()


@pytest.fixture(params=["local", "s3", "gcs"])
def storage(request: pytest.FixtureRequest, tmp_path: Path) -> FileStorage:
    if request.param == "local":
        return LocalFileStorage(tmp_path / "files")
    if request.param == "gcs":
        gcs: GcsEndpoint = request.getfixturevalue("gcs")
        return GcsFileStorage(
            bucket=gcs.new_bucket(), prefix="evidrion", endpoint_url=gcs.url, anonymous=True
        )
    endpoint: S3Endpoint = request.getfixturevalue("s3")
    return S3FileStorage(
        bucket=endpoint.new_bucket(),
        prefix="evidrion",
        endpoint_url=endpoint.url,
        region=endpoint.region,
        access_key_id=endpoint.access_key_id,
        secret_access_key=endpoint.secret_access_key,
    )


def test_a_saved_file_opens_locally_with_the_same_bytes(storage: FileStorage) -> None:
    key = storage.save(owner_id="owner-1", document_id="doc-1", stream=io.BytesIO(b"%PDF-1.7 x"))
    with storage.open_local(key) as path:
        assert path.read_bytes() == b"%PDF-1.7 x"


def test_keys_do_not_contain_the_owner_id(storage: FileStorage) -> None:
    key = storage.save(owner_id="person@example.org", document_id="d", stream=io.BytesIO(b"x"))
    assert "person" not in key and key.endswith("/d.pdf")


def test_a_large_stream_is_stored_whole(storage: FileStorage) -> None:
    """Above the multipart threshold, so the S3 path uploads in parts."""
    data = os.urandom(20 * 1024 * 1024 + 123)
    key = storage.save(owner_id="o", document_id="big", stream=io.BytesIO(data))
    with storage.open_local(key) as path:
        assert path.stat().st_size == len(data)
        assert path.read_bytes() == data


def test_opening_a_missing_key_raises_file_not_found(storage: FileStorage) -> None:
    with pytest.raises(FileNotFoundError), storage.open_local("nobody/missing.pdf"):
        pass


def test_reading_a_missing_key_raises_file_not_found(storage: FileStorage) -> None:
    with pytest.raises(FileNotFoundError):
        storage.read_bytes("jobs/none/extract.json")


def test_write_then_read_replaces_what_was_there(storage: FileStorage) -> None:
    storage.write_bytes("jobs/j1/extract.json", b"first")
    storage.write_bytes("jobs/j1/extract.json", b"second")
    assert storage.read_bytes("jobs/j1/extract.json") == b"second"


def test_delete_is_idempotent(storage: FileStorage) -> None:
    key = storage.save(owner_id="o", document_id="d", stream=io.BytesIO(b"x"))
    storage.delete(key)
    storage.delete(key)
    with pytest.raises(FileNotFoundError), storage.open_local(key):
        pass


def test_delete_prefix_removes_only_that_folder(storage: FileStorage) -> None:
    storage.write_bytes("jobs/a/extract.json", b"1")
    storage.write_bytes("jobs/a/chunk.json", b"2")
    storage.write_bytes("jobs/ab/extract.json", b"3")  # shares the text prefix, not the folder
    storage.delete_prefix("jobs/a/")
    storage.delete_prefix("jobs/never-written/")
    with pytest.raises(FileNotFoundError):
        storage.read_bytes("jobs/a/extract.json")
    assert storage.read_bytes("jobs/ab/extract.json") == b"3"


def test_delete_prefix_must_name_a_folder(storage: FileStorage) -> None:
    with pytest.raises(ValueError):
        storage.delete_prefix("jobs/a")


@pytest.mark.parametrize("key", ["../outside.pdf", "/abs.pdf", "a//b.pdf", "a\\b.pdf", "", "a/./b"])
def test_keys_that_could_escape_are_refused(storage: FileStorage, key: str) -> None:
    with pytest.raises(ValueError):
        storage.write_bytes(key, b"x")


def test_the_temporary_download_is_removed_afterwards(storage: FileStorage) -> None:
    key = storage.save(owner_id="o", document_id="d", stream=io.BytesIO(b"x"))
    with storage.open_local(key) as path:
        seen = path
    if isinstance(storage, S3FileStorage | GcsFileStorage):
        assert not seen.exists()
    else:  # local storage hands out the stored file itself, which must stay
        assert seen.exists()


def test_list_keys_returns_every_object_with_a_time(storage: FileStorage) -> None:
    storage.write_bytes("jobs/a/extract.json", b"1")
    key = storage.save(owner_id="o", document_id="d", stream=io.BytesIO(b"x"))
    listed = {o.key: o.modified for o in storage.list_keys()}
    assert set(listed) == {"jobs/a/extract.json", key}  # the bucket prefix is not shown
    assert all(m.tzinfo is not None for m in listed.values())
    assert [o.key for o in storage.list_keys("jobs/")] == ["jobs/a/extract.json"]


def test_list_keys_pages_past_a_thousand(storage: FileStorage) -> None:
    for n in range(1005):
        storage.write_bytes(f"jobs/many/{n:04d}.json", b"")
    assert sum(1 for _ in storage.list_keys("jobs/many/")) == 1005
    storage.delete_prefix("jobs/many/")
    assert list(storage.list_keys("jobs/many/")) == []
