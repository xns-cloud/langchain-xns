"""XNSLoader / XNSBlobLoader behaviour against a fake S3 client."""

from __future__ import annotations

import pytest

from langchain_xns import XNSBlobLoader, XNSLoader, XNSObjectTooLargeError


def test_loads_documents_with_uri_metadata(fake_s3):
    fake_s3.put("notes/a.md", b"alpha")
    fake_s3.put("notes/b.md", b"beta")

    docs = XNSLoader("corp", client=fake_s3).load()

    assert [d.page_content for d in docs] == ["alpha", "beta"]
    first = docs[0]
    assert first.id == "s3://corp/notes/a.md"
    assert first.metadata["source"] == "s3://corp/notes/a.md"
    assert first.metadata["bucket"] == "corp"
    assert first.metadata["key"] == "notes/a.md"
    assert first.metadata["size"] == 5
    assert first.metadata["content_type"] == "text/plain"
    assert first.metadata["last_modified"].startswith("2026-08-17")
    assert '"' not in first.metadata["etag"]


def test_prefix_is_pushed_to_the_server(fake_s3):
    fake_s3.put("keep/a.txt", b"a")
    fake_s3.put("drop/b.txt", b"b")

    docs = XNSLoader("corp", "keep/", client=fake_s3).load()

    assert [d.metadata["key"] for d in docs] == ["keep/a.txt"]
    listed = [kwargs for name, kwargs in fake_s3.calls if name == "list_objects_v2"]
    assert listed[0]["Prefix"] == "keep/"


def test_suffix_and_glob_filters_avoid_fetching_bodies(fake_s3):
    fake_s3.put("a.md", b"keep")
    fake_s3.put("b.csv", b"skip")
    fake_s3.put("draft-c.md", b"skip")

    docs = XNSLoader("corp", suffixes=(".md",), glob="[!d]*", client=fake_s3).load()

    assert [d.metadata["key"] for d in docs] == ["a.md"]
    fetched = [kwargs["Key"] for name, kwargs in fake_s3.calls if name == "get_object"]
    assert fetched == ["a.md"]


def test_directory_placeholder_keys_are_skipped(fake_s3):
    fake_s3.put("folder/", b"")
    fake_s3.put("folder/real.txt", b"x")

    docs = XNSLoader("corp", client=fake_s3).load()

    assert [d.metadata["key"] for d in docs] == ["folder/real.txt"]


def test_pagination_walks_every_page(fake_s3):
    fake_s3.page_size = 2
    for i in range(5):
        fake_s3.put(f"k{i}.txt", str(i).encode())

    docs = XNSLoader("corp", client=fake_s3).load()

    assert [d.page_content for d in docs] == ["0", "1", "2", "3", "4"]
    assert len([1 for name, _ in fake_s3.calls if name == "list_objects_v2"]) == 3


def test_multibyte_characters_survive_chunk_boundaries(fake_s3):
    text = "héllo wörld — ünïcode " * 20
    fake_s3.put("u.txt", text.encode("utf-8"))

    docs = XNSLoader("corp", client=fake_s3).load()

    assert docs[0].page_content == text


def test_oversize_object_raises_before_the_body_is_fetched(fake_s3):
    fake_s3.put("big.txt", b"x" * 100)

    with pytest.raises(XNSObjectTooLargeError) as excinfo:
        XNSLoader("corp", max_bytes=10, client=fake_s3).load()

    assert "s3://corp/big.txt" in str(excinfo.value)
    assert not [1 for name, _ in fake_s3.calls if name == "get_object"]


def test_oversize_object_can_be_skipped(fake_s3):
    fake_s3.put("big.txt", b"x" * 100)
    fake_s3.put("small.txt", b"ok")

    docs = XNSLoader("corp", max_bytes=10, on_oversize="skip", client=fake_s3).load()

    assert [d.metadata["key"] for d in docs] == ["small.txt"]


def test_invalid_on_oversize_is_rejected(fake_s3):
    with pytest.raises(ValueError, match="on_oversize"):
        XNSLoader("corp", on_oversize="ignore", client=fake_s3)


def test_lazy_load_does_not_read_everything_up_front(fake_s3):
    for i in range(3):
        fake_s3.put(f"k{i}.txt", str(i).encode())

    iterator = XNSLoader("corp", client=fake_s3).lazy_load()
    first = next(iterator)

    assert first.page_content == "0"
    fetched = [kwargs["Key"] for name, kwargs in fake_s3.calls if name == "get_object"]
    assert fetched == ["k0.txt"]


def test_metadata_fn_can_rewrite_metadata(fake_s3):
    fake_s3.put("a.txt", b"x")

    docs = XNSLoader(
        "corp",
        client=fake_s3,
        metadata_fn=lambda meta, entry: {**meta, "team": "research"},
    ).load()

    assert docs[0].metadata["team"] == "research"


def test_bucket_is_required(fake_s3):
    with pytest.raises(ValueError, match="bucket is required"):
        XNSLoader("", client=fake_s3)


def test_blob_loader_yields_bytes_and_mimetype(fake_s3):
    fake_s3.put("scan.pdf", b"%PDF-1.4 fake", content_type="application/pdf")
    fake_s3.put("notes.md", b"text")

    blobs = list(XNSBlobLoader("corp", suffixes=(".pdf",), client=fake_s3).yield_blobs())

    assert len(blobs) == 1
    assert blobs[0].as_bytes() == b"%PDF-1.4 fake"
    assert blobs[0].mimetype == "application/pdf"
    assert blobs[0].path == "s3://corp/scan.pdf"
    assert blobs[0].metadata["key"] == "scan.pdf"
