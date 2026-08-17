"""End-to-end checks against a real XNS Relayer.

Skipped unless ``XNS_TEST_ENDPOINT`` is set. Credentials come from the usual
resolution chain, so with ``~/.xns/credentials`` in place this is enough::

    XNS_TEST_ENDPOINT=1 pytest -m live

The suite creates a uniquely named bucket, exercises the public surface, and
removes everything it created.
"""

from __future__ import annotations

import os
import uuid

import pytest

from langchain_xns import XNSBlobLoader, XNSByteStore, XNSLoader, resolve_config
from langchain_xns._client import build_s3_client

pytestmark = pytest.mark.live

if not os.environ.get("XNS_TEST_ENDPOINT"):
    pytest.skip("set XNS_TEST_ENDPOINT to run live tests", allow_module_level=True)


@pytest.fixture(scope="module")
def bucket():
    config = resolve_config()
    client = build_s3_client(config)
    name = f"langchain-xns-test-{uuid.uuid4().hex[:12]}"

    client.create_bucket(Bucket=name)
    try:
        yield name, client
    finally:
        keys = []
        token = None
        while True:
            kwargs = {"Bucket": name}
            if token:
                kwargs["ContinuationToken"] = token
            response = client.list_objects_v2(**kwargs)
            keys.extend(e["Key"] for e in response.get("Contents", []) or [])
            if not response.get("IsTruncated"):
                break
            token = response.get("NextContinuationToken")
        if keys:
            client.delete_objects(
                Bucket=name, Delete={"Objects": [{"Key": k} for k in keys], "Quiet": True}
            )
        client.delete_bucket(Bucket=name)


def test_loader_reads_back_what_was_written(bucket):
    name, client = bucket
    client.put_object(Bucket=name, Key="docs/a.md", Body=b"alpha", ContentType="text/markdown")
    client.put_object(Bucket=name, Key="docs/b.txt", Body=b"beta", ContentType="text/plain")
    client.put_object(Bucket=name, Key="other/c.md", Body=b"gamma", ContentType="text/markdown")

    docs = XNSLoader(name, "docs/", suffixes=(".md",)).load()

    assert [d.page_content for d in docs] == ["alpha"]
    assert docs[0].metadata["source"] == f"s3://{name}/docs/a.md"
    assert docs[0].metadata["size"] == 5
    assert docs[0].metadata["etag"]
    assert docs[0].metadata["content_type"] == "text/markdown"
    assert docs[0].metadata["last_modified"]


def test_unicode_survives_a_real_round_trip(bucket):
    name, client = bucket
    text = "héllo wörld — ünïcode " * 500
    client.put_object(Bucket=name, Key="u/big.txt", Body=text.encode("utf-8"))

    docs = XNSLoader(name, "u/", chunk_size=7).load()

    assert docs[0].page_content == text


def test_pagination_against_the_real_gateway(bucket):
    name, client = bucket
    for i in range(12):
        client.put_object(Bucket=name, Key=f"page/{i:03d}.txt", Body=str(i).encode())

    docs = XNSLoader(name, "page/").load()

    assert len(docs) == 12


def test_blob_loader_preserves_bytes_and_mimetype(bucket):
    name, client = bucket
    payload = bytes(range(256))
    client.put_object(
        Bucket=name, Key="bin/blob.bin", Body=payload, ContentType="application/octet-stream"
    )

    blobs = [b for b in XNSBlobLoader(name, "bin/").yield_blobs()]

    assert len(blobs) == 1
    assert blobs[0].as_bytes() == payload
    assert blobs[0].mimetype == "application/octet-stream"


def test_byte_store_full_contract(bucket):
    name, _ = bucket
    store = XNSByteStore(name, prefix="store/")

    store.mset([("a", b"one"), ("b", b"two")])

    assert store.mget(["a", "b", "missing"]) == [b"one", b"two", None]
    assert sorted(store.yield_keys()) == ["a", "b"]

    store.mdelete(["a", "missing"])

    assert store.mget(["a", "b"]) == [None, b"two"]


def test_virtual_hosted_addressing(bucket):
    """Exercise addressing_style='virtual' against the endpoint under test.

    botocore silently falls back to path-style when the endpoint host is a bare
    IP, because a bucket name cannot be prefixed onto one. Against such an
    endpoint this asserts the fallback rather than pretending it proved
    virtual-hosted addressing — that needs a DNS-resolvable endpoint with a
    wildcard record, which a bring-up box does not have.
    """
    import ipaddress
    from urllib.parse import urlparse

    name, client = bucket
    client.put_object(Bucket=name, Key="vh/a.txt", Body=b"x")

    loader = XNSLoader(name, "vh/", addressing_style="virtual")

    sent: list[str] = []
    loader.client.meta.events.register(
        "before-send.s3", lambda request, **kwargs: sent.append(request.url)
    )
    docs = loader.load()

    assert [d.page_content for d in docs] == ["x"]
    assert sent, "no request was observed"

    host = urlparse(resolve_config().endpoint).hostname or ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        assert all(f"//{name}." in url for url in sent), (
            f"expected virtual-hosted URLs for {name}, saw {sent[:2]}"
        )
    else:
        assert all(f"/{name}" in url for url in sent), (
            f"expected path-style fallback on an IP endpoint, saw {sent[:2]}"
        )
