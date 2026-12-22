"""PR 2 hardening, at the storage layer: typed failures, no secrets in errors or logs,
provider settings, and the private-bucket check. These run against Moto or a stubbed client,
which proves the code's handling, not any real provider's behaviour."""

import io
import json
import logging
import socket

import boto3
import pytest
from botocore.stub import Stubber

from app.container import build_storage, check_storage_on_start, s3_region
from app.core.errors import StorageUnavailable
from app.core.logging import JsonFormatter, register_secret
from app.storage.s3 import S3FileStorage
from tests.conftest import make_settings
from tests.s3_server import S3Endpoint, s3_server

SECRET = "wJalrXUtnFEMI-K7MDENG-bPxRfiCYEXAMPLEKEY"
ACCESS_KEY = "AKIAIOSFODNN7EXAMPLE"


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def unreachable() -> S3FileStorage:
    return S3FileStorage(
        bucket="b",
        endpoint_url=f"http://127.0.0.1:{closed_port()}",
        region="us-east-1",
        access_key_id=ACCESS_KEY,
        secret_access_key=SECRET,
        connect_timeout=0.5,
        read_timeout=0.5,
        max_attempts=1,
    )


def stubbed() -> tuple[S3FileStorage, Stubber]:
    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id=ACCESS_KEY,
        aws_secret_access_key=SECRET,
    )
    return S3FileStorage(bucket="b", client=client, anonymous_client=client), Stubber(client)


# --- failures are typed and carry no secrets ---------------------------------------------------


@pytest.mark.parametrize("operation", ["save", "read", "write", "delete", "open", "list"])
def test_an_unreachable_store_raises_storage_unavailable(operation: str) -> None:
    storage = unreachable()
    with pytest.raises(StorageUnavailable) as caught:
        if operation == "save":
            storage.save(owner_id="o", document_id="d", stream=io.BytesIO(b"x"))
        elif operation == "read":
            storage.read_bytes("jobs/a/extract.json")
        elif operation == "write":
            storage.write_bytes("jobs/a/extract.json", b"x")
        elif operation == "delete":
            storage.delete("a/b.pdf")
        elif operation == "open":
            with storage.open_local("a/b.pdf"):
                pass
        else:
            list(storage.list_keys())
    text = f"{caught.value} {caught.value!r} {caught.value.reason}"
    assert SECRET not in text and ACCESS_KEY not in text
    assert caught.value.status_code == 503 and caught.value.__cause__ is None


def test_a_refused_request_reports_only_the_provider_code() -> None:
    storage, stub = stubbed()
    stub.add_client_error(
        "delete_object",
        service_error_code="AccessDenied",
        service_message=f"Access Denied for {ACCESS_KEY}",
        http_status_code=403,
    )
    with stub, pytest.raises(StorageUnavailable) as caught:
        storage.delete("a/b.pdf")
    assert caught.value.reason == "AccessDenied"
    assert ACCESS_KEY not in str(caught.value)


def test_a_signature_error_does_not_echo_the_request() -> None:
    storage, stub = stubbed()
    stub.add_client_error(
        "get_object",
        service_error_code="SignatureDoesNotMatch",
        service_message=f"StringToSign AWS4-HMAC-SHA256 {ACCESS_KEY}",
        http_status_code=403,
    )
    with stub, pytest.raises(StorageUnavailable) as caught:
        storage.read_bytes("jobs/a/extract.json")
    assert caught.value.reason == "SignatureDoesNotMatch"
    assert "StringToSign" not in str(caught.value)


def test_a_partial_folder_delete_is_a_failure() -> None:
    storage, stub = stubbed()
    stub.add_response(
        "list_objects_v2",
        {"Contents": [{"Key": "jobs/a/extract.json"}], "IsTruncated": False},
    )
    stub.add_response(
        "delete_objects",
        {"Errors": [{"Key": "jobs/a/extract.json", "Code": "AccessDenied", "Message": "no"}]},
    )
    with stub, pytest.raises(StorageUnavailable) as caught:
        storage.delete_prefix("jobs/a/")
    assert caught.value.reason == "AccessDenied"


def test_a_missing_object_is_file_not_found_not_unavailable() -> None:
    storage, stub = stubbed()
    stub.add_client_error("get_object", service_error_code="NoSuchKey", http_status_code=404)
    with stub, pytest.raises(FileNotFoundError):
        storage.read_bytes("jobs/a/extract.json")


def test_logs_never_contain_configured_secrets_or_access_key_ids() -> None:
    register_secret(SECRET)
    record = logging.LogRecord("app", logging.WARNING, __file__, 1, f"key {SECRET}", (), None)
    record.ctx = {"detail": f"id {ACCESS_KEY} secret {SECRET}"}
    line = JsonFormatter().format(record)
    assert SECRET not in line and ACCESS_KEY not in line
    assert json.loads(line)["detail"] == "id [REDACTED] secret [REDACTED]"


def test_settings_never_print_the_secret_key() -> None:
    settings = make_settings(storage_backend="s3", s3_bucket="b", s3_secret_access_key=SECRET)
    assert SECRET not in repr(settings) and SECRET not in str(settings.model_dump())


# --- provider settings ------------------------------------------------------------------------


def test_r2_is_signed_for_the_auto_region() -> None:
    settings = make_settings(
        storage_backend="s3",
        s3_bucket="rulebooks",
        s3_endpoint_url="https://0123456789abcdef.r2.cloudflarestorage.com",
    )
    assert s3_region(settings) == "auto"
    storage = build_storage(settings)
    assert isinstance(storage, S3FileStorage)
    client = storage.client
    assert client.meta.region_name == "auto"
    assert client.meta.endpoint_url == "https://0123456789abcdef.r2.cloudflarestorage.com"
    # Checksums only where required, for S3-compatible stores.
    assert client.meta.config.request_checksum_calculation == "when_required"


def test_aws_keeps_its_own_region_and_default_checksums() -> None:
    settings = make_settings(storage_backend="s3", s3_bucket="b", s3_region="ap-south-1")
    storage = build_storage(settings)
    assert isinstance(storage, S3FileStorage)
    assert storage.client.meta.region_name == "ap-south-1"
    assert storage.client.meta.config.request_checksum_calculation == "when_supported"


def test_path_addressing_and_timeouts_reach_the_client() -> None:
    settings = make_settings(
        storage_backend="s3",
        s3_bucket="b",
        s3_endpoint_url="https://minio.internal:9000",
        s3_region="us-east-1",
        s3_addressing_style="path",
        s3_connect_timeout_seconds=3,
        s3_read_timeout_seconds=30,
        s3_max_attempts=4,
    )
    storage = build_storage(settings)
    assert isinstance(storage, S3FileStorage)
    config = storage.client.meta.config
    assert config.s3 == {"addressing_style": "path"}
    assert (config.connect_timeout, config.read_timeout) == (3, 30)
    assert config.retries == {"total_max_attempts": 4, "mode": "standard"}


@pytest.mark.parametrize(
    ("endpoint", "environment"),
    [("minio.internal:9000", "development"), ("http://storage.example.org", "production")],
)
def test_bad_or_plain_http_endpoints_are_refused(endpoint: str, environment: str) -> None:
    with pytest.raises(ValueError, match="S3_ENDPOINT_URL"):
        make_settings(
            environment=environment,
            storage_backend="s3",
            s3_bucket="b",
            s3_endpoint_url=endpoint,
            cookie_secure=True,
            auth_mode="session",
        )


# --- the private-bucket check -------------------------------------------------------------------


def make_public(s3: S3Endpoint, bucket: str) -> None:
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": "*",
                "Action": "s3:GetObject",
                "Resource": f"arn:aws:s3:::{bucket}/*",
            }
        ],
    }
    s3.client().put_bucket_policy(Bucket=bucket, Policy=json.dumps(policy))


def test_a_public_bucket_policy_is_detected() -> None:
    with s3_server() as s3:
        bucket = s3.new_bucket()
        make_public(s3, bucket)
        storage = S3FileStorage(
            bucket=bucket,
            endpoint_url=s3.url,
            region=s3.region,
            access_key_id=s3.access_key_id,
            secret_access_key=s3.secret_access_key,
        )
        result = storage.check()
        assert result.read_write is True and result.publicly_readable is True
        assert not result.ok
        assert s3.client().list_objects_v2(Bucket=bucket).get("KeyCount", 0) == 0


def test_a_bucket_without_a_public_policy_is_private() -> None:
    with s3_server() as s3:
        storage = S3FileStorage(
            bucket=s3.new_bucket(),
            endpoint_url=s3.url,
            region=s3.region,
            access_key_id=s3.access_key_id,
            secret_access_key=s3.secret_access_key,
        )
        result = storage.check()
        assert result.publicly_readable is False and result.ok


def test_an_anonymous_check_that_gets_no_answer_is_unknown() -> None:
    storage, stub = stubbed()
    stub.add_client_error(
        "get_object", service_error_code="ServiceUnavailable", http_status_code=503
    )
    stub.add_client_error("get_object", service_error_code="NoSuchKey", http_status_code=404)
    stub.add_client_error("get_object", service_error_code="AccessDenied", http_status_code=403)
    with stub:
        assert storage.anonymous_read_allowed("healthcheck/probe.txt") is None
        assert storage.anonymous_read_allowed("healthcheck/probe.txt") is None
        assert storage.anonymous_read_allowed("healthcheck/probe.txt") is False


def test_production_refuses_to_start_on_a_public_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    with s3_server() as s3:
        settings = make_settings(
            environment="production",
            auth_mode="session",
            cookie_secure=True,
            storage_backend="s3",
            s3_bucket=s3.new_bucket(),
            s3_endpoint_url="https://placeholder.example.org",
        )
        make_public(s3, str(settings.s3_bucket))
        storage = S3FileStorage(
            bucket=str(settings.s3_bucket),
            endpoint_url=s3.url,
            region=s3.region,
            access_key_id=s3.access_key_id,
            secret_access_key=s3.secret_access_key,
        )
        with pytest.raises(RuntimeError, match="publicly readable"):
            check_storage_on_start(settings, storage)
        check_storage_on_start(
            settings.model_copy(update={"storage_require_private": False}), storage
        )


def test_an_unreachable_store_at_startup_only_warns(caplog: pytest.LogCaptureFixture) -> None:
    settings = make_settings(
        environment="production",
        auth_mode="session",
        cookie_secure=True,
        storage_backend="s3",
        s3_bucket="b",
    )
    with caplog.at_level(logging.WARNING):
        check_storage_on_start(settings, unreachable())
    assert "storage_check_failed" in caplog.text
