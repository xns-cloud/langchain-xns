"""A LangChain ``ByteStore`` backed by an XNS bucket."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

from langchain_core.stores import ByteStore

from ._client import DEFAULT_ADDRESSING_STYLE, build_s3_client
from ._config import XNSConfig, resolve_config

#: ``DeleteObjects`` accepts at most 1000 keys per request.
DELETE_BATCH_SIZE = 1000

_NOT_FOUND_CODES = frozenset({"NoSuchKey", "404", "NotFound"})


def _is_not_found(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return exc.__class__.__name__ == "NoSuchKey"
    error = response.get("Error") or {}
    status = str((response.get("ResponseMetadata") or {}).get("HTTPStatusCode", ""))
    return str(error.get("Code", "")) in _NOT_FOUND_CODES or status == "404"


class XNSByteStore(ByteStore):
    """Persist arbitrary bytes in an XNS bucket, keyed by string.

    This is the store LangChain's caches, ``CacheBackedEmbeddings``, and
    ``MultiVectorRetriever`` expect::

        from langchain.embeddings import CacheBackedEmbeddings
        from langchain_xns import XNSByteStore

        store = XNSByteStore("agent-cache", prefix="embeddings/")
        embedder = CacheBackedEmbeddings.from_bytes_store(underlying, store)

    Reads are unmetered on XNS, so unlike an egress-billed backend there is no
    cost argument for adding a local cache layer in front of this store.

    Args:
        bucket: Bucket to store objects in.
        prefix: Key prefix applied to every stored key. Lets several stores
            share one bucket without colliding.
        content_type: ``Content-Type`` written with each object.
        endpoint: Relayer S3 endpoint. Resolved from environment or
            ``~/.xns/credentials`` when omitted.
        access_key_id: S3 access key ID. Resolved like ``endpoint``.
        secret_access_key: S3 secret access key. Resolved like ``endpoint``.
        region: SigV4 region string. Defaults to ``us-east-1``.
        profile: Profile name in the credentials file.
        addressing_style: ``"path"`` (default) or ``"virtual"``.
        client: Pre-built S3 client. Bypasses credential resolution.
        client_kwargs: Extra keyword arguments for ``boto3.client``.
    """

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        *,
        content_type: str = "application/octet-stream",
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
        self.content_type = content_type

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

    def _object_key(self, key: str) -> str:
        return f"{self.prefix}{key}"

    def mget(self, keys: Sequence[str]) -> list[bytes | None]:
        """Return the value for each key, or ``None`` where the key is absent."""
        values: list[bytes | None] = []
        for key in keys:
            try:
                response = self.client.get_object(Bucket=self.bucket, Key=self._object_key(key))
            except Exception as exc:  # noqa: BLE001 - re-raised unless it is a miss
                if _is_not_found(exc):
                    values.append(None)
                    continue
                raise
            values.append(response["Body"].read())
        return values

    def mset(self, key_value_pairs: Sequence[tuple[str, bytes]]) -> None:
        """Write each key/value pair."""
        for key, value in key_value_pairs:
            self.client.put_object(
                Bucket=self.bucket,
                Key=self._object_key(key),
                Body=value,
                ContentType=self.content_type,
            )

    def mdelete(self, keys: Sequence[str]) -> None:
        """Delete the given keys. Absent keys are not an error."""
        batch: list[dict[str, str]] = []
        for key in keys:
            batch.append({"Key": self._object_key(key)})
            if len(batch) == DELETE_BATCH_SIZE:
                self._delete_batch(batch)
                batch = []
        if batch:
            self._delete_batch(batch)

    def _delete_batch(self, batch: list[dict[str, str]]) -> None:
        try:
            self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": batch, "Quiet": True})
        except AttributeError:
            for item in batch:
                self.client.delete_object(Bucket=self.bucket, Key=item["Key"])

    def yield_keys(self, *, prefix: str | None = None) -> Iterator[str]:
        """Yield stored keys, with the store's own prefix stripped back off."""
        list_prefix = self._object_key(prefix or "")
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self.bucket}
            if list_prefix:
                kwargs["Prefix"] = list_prefix
            if token:
                kwargs["ContinuationToken"] = token

            response = self.client.list_objects_v2(**kwargs)
            for entry in response.get("Contents", []) or []:
                key = entry["Key"]
                if self.prefix and key.startswith(self.prefix):
                    key = key[len(self.prefix) :]
                yield key

            if not response.get("IsTruncated"):
                return
            token = response.get("NextContinuationToken")
            if not token:
                return
