"""XNSByteStore behaviour against a fake S3 client."""

from __future__ import annotations

import pytest

from langchain_xns import XNSByteStore


def test_roundtrip(fake_s3):
    store = XNSByteStore("cache", client=fake_s3)

    store.mset([("a", b"one"), ("b", b"two")])

    assert store.mget(["a", "b"]) == [b"one", b"two"]


def test_missing_keys_return_none_not_an_error(fake_s3):
    store = XNSByteStore("cache", client=fake_s3)
    store.mset([("present", b"x")])

    assert store.mget(["present", "absent"]) == [b"x", None]


def test_non_404_errors_are_not_swallowed(fake_s3):
    from conftest import FakeClientError

    def boom(**kwargs):
        raise FakeClientError("AccessDenied", 403)

    fake_s3.get_object = boom
    store = XNSByteStore("cache", client=fake_s3)

    with pytest.raises(FakeClientError):
        store.mget(["a"])


def test_prefix_namespaces_the_bucket(fake_s3):
    store = XNSByteStore("cache", prefix="embeddings/", client=fake_s3)

    store.mset([("k", b"v")])

    assert "embeddings/k" in fake_s3.objects
    assert store.mget(["k"]) == [b"v"]
    assert list(store.yield_keys()) == ["k"]


def test_yield_keys_filters_by_prefix(fake_s3):
    store = XNSByteStore("cache", prefix="ns/", client=fake_s3)
    store.mset([("alpha", b"1"), ("beta", b"2"), ("alpaca", b"3")])

    assert sorted(store.yield_keys(prefix="alp")) == ["alpaca", "alpha"]


def test_yield_keys_paginates(fake_s3):
    fake_s3.page_size = 2
    store = XNSByteStore("cache", client=fake_s3)
    store.mset([(f"k{i}", b"v") for i in range(5)])

    assert sorted(store.yield_keys()) == ["k0", "k1", "k2", "k3", "k4"]


def test_mdelete_removes_keys_and_tolerates_absent_ones(fake_s3):
    store = XNSByteStore("cache", client=fake_s3)
    store.mset([("a", b"1"), ("b", b"2")])

    store.mdelete(["a", "never-existed"])

    assert store.mget(["a", "b"]) == [None, b"2"]


def test_mdelete_batches_at_the_s3_limit(fake_s3):
    store = XNSByteStore("cache", client=fake_s3)
    store.mdelete([f"k{i}" for i in range(1001)])

    batches = [kwargs for name, kwargs in fake_s3.calls if name == "delete_objects"]
    assert [len(b["Delete"]["Objects"]) for b in batches] == [1000, 1]


def test_content_type_is_written(fake_s3):
    store = XNSByteStore("cache", content_type="application/json", client=fake_s3)
    store.mset([("a", b"{}")])

    put = [kwargs for name, kwargs in fake_s3.calls if name == "put_object"][0]
    assert put["ContentType"] == "application/json"


def test_bucket_is_required(fake_s3):
    with pytest.raises(ValueError, match="bucket is required"):
        XNSByteStore("", client=fake_s3)
