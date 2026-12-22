"""A Google Cloud Storage emulator for tests (fake-gcs-server, run as a container).

Locally: docker run -d --rm -p 4443:4443 fsouza/fake-gcs-server -scheme http -port 4443
then set TEST_GCS_ENDPOINT=http://localhost:4443. Without it the GCS tests are skipped, except
in CI (REQUIRE_GCS_TESTS=1), where a missing emulator is a failure, not a silent skip.
"""

import os
import uuid
from dataclasses import dataclass

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage


@dataclass(frozen=True)
class GcsEndpoint:
    url: str

    def client(self) -> storage.Client:
        return storage.Client(
            project="test",
            credentials=AnonymousCredentials(),
            client_options={"api_endpoint": self.url},
        )

    def new_bucket(self) -> str:
        name = f"test-{uuid.uuid4().hex[:12]}"
        self.client().create_bucket(name)
        return name


def gcs_endpoint() -> GcsEndpoint:
    url = os.environ.get("TEST_GCS_ENDPOINT")
    if not url:
        if os.environ.get("REQUIRE_GCS_TESTS") == "1":
            pytest.fail("REQUIRE_GCS_TESTS=1 but TEST_GCS_ENDPOINT is not set")
        pytest.skip("no GCS emulator (set TEST_GCS_ENDPOINT)")
    return GcsEndpoint(url=url.rstrip("/"))
