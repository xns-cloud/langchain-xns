"""Document and blob loaders that read from an XNS Relayer bucket."""

from __future__ import annotations

import codecs
import fnmatch
from collections.abc import Callable, Iterator, Sequence
from typing import Any

from langchain_core.document_loaders import BaseLoader
from langchain_core.document_loaders.blob_loaders import Blob, BlobLoader
from langchain_core.documents import Document

from ._client import DEFAULT_ADDRESSING_STYLE, build_s3_client
from ._config import XNSConfig, resolve_config

#: Objects larger than this are not decoded into a ``Document`` by default.
#: Text documents are rarely this big; a hit usually means the key is a media
#: file that belongs in :class:`XNSBlobLoader` instead.
DEFAULT_MAX_BYTES = 64 * 1024 * 1024

#: Streaming read size. Bodies are never buffered whole before decoding.
DEFAULT_CHUNK_SIZE = 1024 * 1024


class XNSObjectTooLargeError(ValueError):
    """Raised when an object exceeds ``max_bytes``."""


class _XNSObjectSource:
    """Shared bucket-walking machinery for the loaders in this module.

    Subclasses get a configured S3 client, prefix/suffix filtering, and a
    listing walk that reports object size *before* any body is fetched.
    """

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        *,
        suffixes: Sequence[str] | None = None,
        glob: str | None = None,
        endpoint: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        region: str | None = None,
        profile: str | None = None,
        addressing_style: str = DEFAULT_ADDRESSING_STYLE,
        client: Any | None = None,
        client_kwargs: dict[str, Any] | None = None,
    ) -> None:
        if not bucket:
            raise ValueError("bucket is required")

        self.bucket = bucket
        self.prefix = prefix
        self.suffixes = tuple(suffixes) if suffixes else None
        self.glob = glob

        self._config: XNSConfig | None = None
        if client is None:
            self._config = resolve_config(
                endpoint=endpoint,
                access_key_id=access_key_id,
                secret_access_key=secret_access_key,
                region=region,
                profile=profile,
            )
            self.client = build_s3_client(
                self._config,
                addressing_style=addressing_style,
                client_kwargs=client_kwargs,
            )
        else:
            self.client = client

    @property
    def config(self) -> XNSConfig | None:
        """Resolved config, or ``None`` when a client was injected."""
        return self._config

    def _matches(self, key: str) -> bool:
        if key.endswith("/"):
            return False
        if self.suffixes and not key.endswith(self.suffixes):
            return False
        if self.glob and not fnmatch.fnmatch(key, self.glob):
            return False
        return True

    def _walk(self) -> Iterator[dict[str, Any]]:
        """Yield matching ``ListObjectsV2`` entries, one page at a time."""
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self.bucket}
            if self.prefix:
                kwargs["Prefix"] = self.prefix
            if token:
                kwargs["ContinuationToken"] = token

            response = self.client.list_objects_v2(**kwargs)
            for entry in response.get("Contents", []) or []:
                if self._matches(entry["Key"]):
                    yield entry

            if not response.get("IsTruncated"):
                return
            token = response.get("NextContinuationToken")
            if not token:
                return

    def _uri(self, key: str) -> str:
        return f"s3://{self.bucket}/{key}"

    def _base_metadata(self, entry: dict[str, Any], response: dict[str, Any]) -> dict[str, Any]:
        key = entry["Key"]
        last_modified = entry.get("LastModified") or response.get("LastModified")
        metadata: dict[str, Any] = {
            "source": self._uri(key),
            "bucket": self.bucket,
            "key": key,
            "size": entry.get("Size"),
            "etag": (entry.get("ETag") or response.get("ETag") or "").strip('"') or None,
            "content_type": response.get("ContentType"),
        }
        if last_modified is not None:
            metadata["last_modified"] = (
                last_modified.isoformat() if hasattr(last_modified, "isoformat") else str(last_modified)
            )
        return {k: v for k, v in metadata.items() if v is not None}


class XNSLoader(_XNSObjectSource, BaseLoader):
    """Load text objects from an XNS bucket as LangChain ``Document`` objects.

    With credentials already on the machine — written by the XNS MCP server or
    by ``xns auth login`` — no connection arguments are needed::

        from langchain_xns import XNSLoader

        docs = XNSLoader("corporate-strategy").load()

    Bodies are streamed and decoded incrementally, so a large object is never
    held in memory twice. Objects are filtered on the listing response, which
    means a key excluded by ``suffixes``, ``glob``, or ``max_bytes`` costs no
    transfer at all.

    Args:
        bucket: Bucket to read from.
        prefix: Server-side key prefix. Narrowing here is cheaper than
            filtering client-side.
        suffixes: Only load keys ending in one of these, e.g. ``(".md", ".txt")``.
        glob: Additional ``fnmatch`` pattern applied to the full key.
        endpoint: Relayer S3 endpoint. Resolved from environment or
            ``~/.xns/credentials`` when omitted.
        access_key_id: S3 access key ID. Resolved like ``endpoint``.
        secret_access_key: S3 secret access key. Resolved like ``endpoint``.
        region: SigV4 region string. Defaults to ``us-east-1``.
        profile: Profile name in the credentials file.
        addressing_style: ``"path"`` (default) or ``"virtual"``.
        encoding: Text codec used to decode object bodies.
        errors: Decoder error policy, as accepted by ``bytes.decode``.
        max_bytes: Skip-or-fail threshold for a single object. ``None``
            disables the check.
        on_oversize: ``"raise"`` (default) or ``"skip"`` when an object exceeds
            ``max_bytes``.
        chunk_size: Streaming read size in bytes.
        metadata_fn: Called with ``(metadata, entry)`` to customise a
            document's metadata; must return the metadata dict to use.
        client: Pre-built S3 client. Bypasses all credential resolution —
            useful in tests.
        client_kwargs: Extra keyword arguments for ``boto3.client``.
    """

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        *,
        suffixes: Sequence[str] | None = None,
        glob: str | None = None,
        endpoint: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        region: str | None = None,
        profile: str | None = None,
        addressing_style: str = DEFAULT_ADDRESSING_STYLE,
        encoding: str = "utf-8",
        errors: str = "strict",
        max_bytes: int | None = DEFAULT_MAX_BYTES,
        on_oversize: str = "raise",
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        metadata_fn: Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None,
        client: Any | None = None,
        client_kwargs: dict[str, Any] | None = None,
    ) -> None:
        if on_oversize not in ("raise", "skip"):
            raise ValueError("on_oversize must be 'raise' or 'skip'")

        super().__init__(
            bucket,
            prefix,
            suffixes=suffixes,
            glob=glob,
            endpoint=endpoint,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            region=region,
            profile=profile,
            addressing_style=addressing_style,
            client=client,
            client_kwargs=client_kwargs,
        )
        self.encoding = encoding
        self.errors = errors
        self.max_bytes = max_bytes
        self.on_oversize = on_oversize
        self.chunk_size = chunk_size
        self.metadata_fn = metadata_fn

    def lazy_load(self) -> Iterator[Document]:
        """Yield one ``Document`` per matching object, streaming each body."""
        for entry in self._walk():
            key = entry["Key"]
            size = entry.get("Size")

            if self.max_bytes is not None and size is not None and size > self.max_bytes:
                if self.on_oversize == "skip":
                    continue
                raise XNSObjectTooLargeError(
                    f"{self._uri(key)} is {size} bytes, over max_bytes={self.max_bytes}. "
                    "Raise max_bytes, pass on_oversize='skip', or use XNSBlobLoader "
                    "for binary content."
                )

            response = self.client.get_object(Bucket=self.bucket, Key=key)
            text = self._decode_stream(response["Body"])

            metadata = self._base_metadata(entry, response)
            if self.metadata_fn is not None:
                metadata = self.metadata_fn(metadata, entry)

            yield Document(id=self._uri(key), page_content=text, metadata=metadata)

    def _decode_stream(self, body: Any) -> str:
        """Decode a streaming body incrementally, honouring multi-byte splits."""
        decoder = codecs.getincrementaldecoder(self.encoding)(self.errors)
        parts: list[str] = []

        iter_chunks = getattr(body, "iter_chunks", None)
        if iter_chunks is not None:
            for chunk in iter_chunks(chunk_size=self.chunk_size):
                if chunk:
                    parts.append(decoder.decode(chunk))
        else:
            while True:
                chunk = body.read(self.chunk_size)
                if not chunk:
                    break
                parts.append(decoder.decode(chunk))

        parts.append(decoder.decode(b"", final=True))
        return "".join(parts)


class XNSBlobLoader(_XNSObjectSource, BlobLoader):
    """Yield XNS objects as LangChain ``Blob`` objects for parser pipelines.

    Use this for anything that is not plain text — PDFs, audio, images — so the
    bytes go straight to a parser without a decode step::

        from langchain_xns import XNSBlobLoader
        from langchain_community.document_loaders.parsers import PyPDFParser

        for blob in XNSBlobLoader("research", suffixes=(".pdf",)).yield_blobs():
            docs = list(PyPDFParser().lazy_parse(blob))

    Args:
        bucket: Bucket to read from.
        prefix: Server-side key prefix.
        suffixes: Only yield keys ending in one of these.
        glob: Additional ``fnmatch`` pattern applied to the full key.
        endpoint: Relayer S3 endpoint, resolved like :class:`XNSLoader`.
        access_key_id: S3 access key ID, resolved like :class:`XNSLoader`.
        secret_access_key: S3 secret access key, resolved like :class:`XNSLoader`.
        region: SigV4 region string.
        profile: Profile name in the credentials file.
        addressing_style: ``"path"`` (default) or ``"virtual"``.
        client: Pre-built S3 client.
        client_kwargs: Extra keyword arguments for ``boto3.client``.
    """

    def yield_blobs(self) -> Iterator[Blob]:
        """Yield one ``Blob`` per matching object."""
        for entry in self._walk():
            key = entry["Key"]
            response = self.client.get_object(Bucket=self.bucket, Key=key)
            data = response["Body"].read()
            metadata = self._base_metadata(entry, response)

            yield Blob.from_data(
                data,
                mime_type=response.get("ContentType"),
                path=self._uri(key),
                metadata=metadata,
            )
