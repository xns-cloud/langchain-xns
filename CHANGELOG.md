# Changelog

All notable changes to `langchain-xns` are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.3] - 2026-12-28

### Changed

- Package description, docstring and README open with what XNS is for, cloud storage for AI and
  agentic systems, and name the two plans, XNS Flow and XNS Hold.

### Fixed

- The `XNSByteStore` example imports `CacheBackedEmbeddings` from `langchain_classic`, where
  LangChain 1.x keeps it.

## [0.1.2] - 2026-12-11

### Changed

- Package description, docstring and README name both XNS plans, $6 and $12, and say what each is
  for.

## [0.1.1] - 2026-12-10

### Changed

- Package description, docstrings and README name the XNS $12 plan and its terms; the
  `zero-egress` keyword is removed.

## [0.1.0] - 2026-08-17

Initial release.

### Added

- `XNSLoader` — a `BaseLoader` that streams text objects out of an XNS bucket as `Document`
  objects. Server-side `prefix`, plus `suffixes` and `glob` filters applied to the
  `ListObjectsV2` response so excluded keys are never downloaded. Incremental decoding keeps a
  body from being held in memory twice and handles multi-byte characters split across chunk
  boundaries. `max_bytes` (64 MiB default) is checked against the listed size before any fetch;
  `on_oversize` selects raise or skip.
- `XNSBlobLoader` — a `BlobLoader` yielding `Blob` objects with `mimetype` taken from the
  object's `Content-Type`, for PDF/audio/image parser pipelines.
- `XNSByteStore` — a `ByteStore` implementing the full `BaseStore[str, bytes]` contract.
  `mget` returns `None` for absent keys and propagates every other error; `mdelete` batches at
  S3's 1000-key limit; `prefix` namespaces several stores into one bucket.
- Zero-config credential resolution: constructor arguments, then `XNS_*` environment
  variables, then `~/.xns/credentials` (the file the XNS MCP server and `xns auth login`
  write), merged per field. A missing configuration names the missing fields and the MCP
  install path rather than failing with a bare boto3 error.
- Path-style addressing by default, since a self-hosted gateway is often reached by host:port
  during bring-up. `addressing_style="virtual"` selects virtual-hosted.
- `user_agent_extra` identifying `langchain-xns` and its version on every request.

[0.1.3]: https://github.com/xns-cloud/langchain-xns/releases/tag/v0.1.3
[0.1.2]: https://github.com/xns-cloud/langchain-xns/releases/tag/v0.1.2
[0.1.1]: https://github.com/xns-cloud/langchain-xns/releases/tag/v0.1.1
[0.1.0]: https://github.com/xns-cloud/langchain-xns/releases/tag/v0.1.0
