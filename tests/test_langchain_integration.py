"""Real LangChain consumers driving XNSLoader and XNSByteStore.

The rest of the suite proves our boto3 calls are right. This file proves the
objects we hand back are the ones LangChain actually accepts: a byte store
wired into ``CacheBackedEmbeddings`` and ``MultiVectorRetriever``, and
documents fed through a splitter into a vector store.

Everything here runs against the in-memory S3 fake — no device required. The
consumer packages are optional, so each group skips if it is not installed.
"""

from __future__ import annotations

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding, Embeddings

from langchain_xns import XNSByteStore, XNSLoader

EMBED_SIZE = 8


class CountingEmbeddings(Embeddings):
    """Wraps a deterministic embedder and records how often it is asked to work."""

    def __init__(self, size: int = EMBED_SIZE) -> None:
        self._inner = DeterministicFakeEmbedding(size=size)
        self.document_calls = 0
        self.documents_embedded = 0

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.document_calls += 1
        self.documents_embedded += len(texts)
        return self._inner.embed_documents(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._inner.embed_query(text)


# --------------------------------------------------------------------------
# ByteStore consumers
# --------------------------------------------------------------------------


def test_cache_backed_embeddings_round_trip(fake_s3):
    """The second embed of the same text must be served out of XNS."""
    CacheBackedEmbeddings = pytest.importorskip(
        "langchain_classic.embeddings"
    ).CacheBackedEmbeddings

    underlying = CountingEmbeddings()
    store = XNSByteStore("cache", prefix="embeddings/", client=fake_s3)
    embedder = CacheBackedEmbeddings.from_bytes_store(underlying, store, namespace="fake")

    texts = ["alpha document", "beta document"]
    first = embedder.embed_documents(texts)

    assert underlying.documents_embedded == 2
    assert len(fake_s3.objects) == 2
    assert all(k.startswith("embeddings/") for k in fake_s3.objects)

    second = embedder.embed_documents(texts)

    assert second == first
    assert underlying.documents_embedded == 2, "cache miss — XNS did not serve the second call"


def test_cache_survives_a_fresh_store_instance(fake_s3):
    """Proves the cache lives in the bucket, not in process state."""
    CacheBackedEmbeddings = pytest.importorskip(
        "langchain_classic.embeddings"
    ).CacheBackedEmbeddings

    texts = ["persisted document"]
    warm = CacheBackedEmbeddings.from_bytes_store(
        CountingEmbeddings(), XNSByteStore("cache", client=fake_s3), namespace="fake"
    )
    expected = warm.embed_documents(texts)

    cold_underlying = CountingEmbeddings()
    cold = CacheBackedEmbeddings.from_bytes_store(
        cold_underlying, XNSByteStore("cache", client=fake_s3), namespace="fake"
    )

    assert cold.embed_documents(texts) == expected
    assert cold_underlying.documents_embedded == 0


def test_encoder_backed_store_round_trips_documents(fake_s3):
    """``create_kv_docstore`` is how retrievers turn a ByteStore into a docstore."""
    storage = pytest.importorskip("langchain_classic.storage")
    from langchain_core.documents import Document

    docstore = storage.create_kv_docstore(XNSByteStore("docs", client=fake_s3))
    docstore.mset([("d1", Document(page_content="parent one", metadata={"n": 1}))])

    (loaded,) = docstore.mget(["d1"])

    assert isinstance(loaded, Document)
    assert loaded.page_content == "parent one"
    assert loaded.metadata["n"] == 1
    assert docstore.mget(["absent"]) == [None]


def test_multi_vector_retriever_reads_parents_out_of_xns(fake_s3):
    """Child chunks are indexed; the parent documents come back from XNS."""
    multi_vector = pytest.importorskip("langchain_classic.retrievers.multi_vector")
    from langchain_core.documents import Document
    from langchain_core.vectorstores import InMemoryVectorStore

    id_key = "doc_id"
    parents = {
        "p1": Document(page_content="The full text about turbines and rotor blades."),
        "p2": Document(page_content="The full text about sourdough starters."),
    }
    children = [
        Document(page_content="rotor blades", metadata={id_key: "p1"}),
        Document(page_content="sourdough starters", metadata={id_key: "p2"}),
    ]

    vectorstore = InMemoryVectorStore.from_documents(
        children, DeterministicFakeEmbedding(size=EMBED_SIZE)
    )
    retriever = multi_vector.MultiVectorRetriever(
        vectorstore=vectorstore,
        byte_store=XNSByteStore("parents", prefix="mv/", client=fake_s3),
        id_key=id_key,
        # Fake embeddings carry no semantics, so the default k=4 would match
        # every child. k=1 keeps the assertion about the docstore, not ranking.
        search_kwargs={"k": 1},
    )
    retriever.docstore.mset(list(parents.items()))

    assert any(k.startswith("mv/") for k in fake_s3.objects)

    found = retriever.invoke("rotor blades")

    assert [d.page_content for d in found] == [parents["p1"].page_content]


# --------------------------------------------------------------------------
# Loader consumers
# --------------------------------------------------------------------------


def test_documents_are_accepted_by_a_vector_store(fake_s3):
    from langchain_core.vectorstores import InMemoryVectorStore

    fake_s3.put("kb/turbines.md", b"Rotor blades convert wind into torque.")
    fake_s3.put("kb/baking.md", b"A sourdough starter is flour and water.")

    docs = XNSLoader("kb", client=fake_s3).load()
    vectorstore = InMemoryVectorStore.from_documents(
        docs, DeterministicFakeEmbedding(size=EMBED_SIZE)
    )

    (hit,) = vectorstore.similarity_search("A sourdough starter is flour and water.", k=1)

    assert hit.page_content == "A sourdough starter is flour and water."
    assert hit.metadata["source"] == "s3://kb/kb/baking.md"
    assert hit.metadata["key"] == "kb/baking.md"


def test_text_splitter_preserves_our_metadata(fake_s3):
    splitters = pytest.importorskip("langchain_text_splitters")

    body = ("Paragraph about rotor blades. " * 40).encode()
    fake_s3.put("kb/long.md", body)

    docs = XNSLoader("kb", client=fake_s3).load()
    chunks = splitters.RecursiveCharacterTextSplitter(
        chunk_size=100, chunk_overlap=0
    ).split_documents(docs)

    assert len(chunks) > 1
    assert all(c.metadata["source"] == "s3://kb/kb/long.md" for c in chunks)
    assert all(c.metadata["key"] == "kb/long.md" for c in chunks)
    assert all(c.metadata["etag"] == docs[0].metadata["etag"] for c in chunks)


def test_inherited_load_and_split_helper(fake_s3):
    splitters = pytest.importorskip("langchain_text_splitters")

    fake_s3.put("kb/long.md", ("Paragraph about rotor blades. " * 40).encode())

    chunks = XNSLoader("kb", client=fake_s3).load_and_split(
        splitters.RecursiveCharacterTextSplitter(chunk_size=100, chunk_overlap=0)
    )

    assert len(chunks) > 1
    assert all(c.metadata["key"] == "kb/long.md" for c in chunks)


async def test_async_loader_surface_works_over_our_sync_generator(fake_s3):
    """BaseLoader.aload/alazy_load delegate to lazy_load — confirm ours survives it."""
    pytest.importorskip("anyio")

    fake_s3.put("kb/a.md", b"alpha")
    fake_s3.put("kb/b.md", b"beta")

    loader = XNSLoader("kb", client=fake_s3)

    streamed = [doc.page_content async for doc in loader.alazy_load()]
    loaded = await loader.aload()

    assert streamed == ["alpha", "beta"]
    assert [d.page_content for d in loaded] == ["alpha", "beta"]
