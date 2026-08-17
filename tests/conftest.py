"""Shared fixtures: an in-memory stand-in for a boto3 S3 client."""

from __future__ import annotations

import datetime as dt
import hashlib
from typing import Any

import pytest


class FakeClientError(Exception):
    """Mirrors the shape botocore raises, including the ``response`` dict."""

    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.response = {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}


class FakeBody:
    """Stand-in for botocore's ``StreamingBody``, chunked like the real one."""

    def __init__(self, data: bytes, chunk_size: int = 8) -> None:
        self._data = data
        self._chunk_size = chunk_size
        self._pos = 0

    def read(self, size: int | None = None) -> bytes:
        if size is None:
            out, self._pos = self._data[self._pos :], len(self._data)
            return out
        out = self._data[self._pos : self._pos + size]
        self._pos += len(out)
        return out

    def iter_chunks(self, chunk_size: int = 1024):
        # Deliberately ignores the caller's chunk_size and uses a tiny one, so
        # tests exercise multi-chunk decoding of multi-byte characters.
        size = self._chunk_size
        while self._pos < len(self._data):
            yield self.read(size)


class FakeS3:
    """Enough of the S3 API for the loaders and store under test."""

    def __init__(self, objects: dict[str, dict[str, Any]] | None = None) -> None:
        # key -> {"Body": bytes, "ContentType": str}
        self.objects: dict[str, dict[str, Any]] = dict(objects or {})
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.page_size = 1000

    # -- helpers ---------------------------------------------------------

    def put(self, key: str, body: bytes, content_type: str = "text/plain") -> None:
        self.objects[key] = {"Body": body, "ContentType": content_type}

    def _entry(self, key: str) -> dict[str, Any]:
        body = self.objects[key]["Body"]
        return {
            "Key": key,
            "Size": len(body),
            "ETag": '"' + hashlib.md5(body).hexdigest() + '"',  # noqa: S324 - matches S3
            "LastModified": dt.datetime(2026, 8, 17, 12, 0, tzinfo=dt.timezone.utc),
        }

    # -- API surface -----------------------------------------------------

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("list_objects_v2", kwargs))
        prefix = kwargs.get("Prefix", "")
        keys = sorted(k for k in self.objects if k.startswith(prefix))

        start = int(kwargs.get("ContinuationToken") or 0)
        page = keys[start : start + self.page_size]
        end = start + len(page)
        truncated = end < len(keys)

        response: dict[str, Any] = {
            "Contents": [self._entry(k) for k in page],
            "IsTruncated": truncated,
        }
        if truncated:
            response["NextContinuationToken"] = str(end)
        return response

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_object", kwargs))
        key = kwargs["Key"]
        if key not in self.objects:
            raise FakeClientError("NoSuchKey", 404)
        record = self.objects[key]
        entry = self._entry(key)
        return {
            "Body": FakeBody(record["Body"]),
            "ContentType": record.get("ContentType"),
            "ETag": entry["ETag"],
            "LastModified": entry["LastModified"],
        }

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("put_object", kwargs))
        body = kwargs["Body"]
        self.objects[kwargs["Key"]] = {
            "Body": body if isinstance(body, bytes) else bytes(body),
            "ContentType": kwargs.get("ContentType"),
        }
        return {}

    def delete_objects(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("delete_objects", kwargs))
        for item in kwargs["Delete"]["Objects"]:
            self.objects.pop(item["Key"], None)
        return {"Deleted": kwargs["Delete"]["Objects"]}

    def delete_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("delete_object", kwargs))
        self.objects.pop(kwargs["Key"], None)
        return {}


@pytest.fixture
def fake_s3() -> FakeS3:
    return FakeS3()


@pytest.fixture(autouse=True)
def _isolate_env(request, monkeypatch, tmp_path):
    """Keep the developer's real ~/.xns/credentials out of every test.

    Live tests are the exception — they exist precisely to use them.
    """
    if request.node.get_closest_marker("live"):
        return
    for name in (
        "XNS_ENDPOINT",
        "XNS_ACCESS_KEY_ID",
        "XNS_SECRET_ACCESS_KEY",
        "XNS_REGION",
        "XNS_PROFILE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XNS_CREDENTIALS_FILE", str(tmp_path / "absent" / "credentials"))
