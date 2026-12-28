"""LangChain integration for XNS, cloud storage for AI and agentic systems.

XNS Flow: $12.00 per TB per month (1 TB = 1024 GB). Unlimited downloads. No
request fees. 30-day minimum retention, no early-delete fee. Downloads are
unlimited for ordinary use. If one account's traffic ever puts service to other
customers at risk, we'll contact you and may limit it.

XNS Hold: $6.00 per TB per month (1 TB = 1024 GB), with a 100 GB free tier for
new accounts. Downloads are free up to 1x the data you store each month. 30-day
minimum retention, no early-delete fee.

Choose XNS Flow for data you read often, such as AI agents and RAG. Choose XNS
Hold for backups, archives and trying XNS out.

XNS storage is served by a Relayer you run yourself, so there is no shared
hostname and no vendor API key: a connection is an endpoint plus an S3 access
key and secret. When the XNS MCP server or ``xns auth login`` has already
written ``~/.xns/credentials``, these classes need no arguments beyond a bucket.

    from langchain_xns import XNSLoader, XNSByteStore

    docs = XNSLoader("corporate-strategy", suffixes=(".md",)).load()
    store = XNSByteStore("agent-cache", prefix="embeddings/")
"""

from ._config import XNSConfig, XNSConfigError, resolve_config
from .loaders import XNSBlobLoader, XNSLoader, XNSObjectTooLargeError
from .stores import XNSByteStore

__version__ = "0.1.3"

__all__ = [
    "XNSBlobLoader",
    "XNSByteStore",
    "XNSConfig",
    "XNSConfigError",
    "XNSLoader",
    "XNSObjectTooLargeError",
    "__version__",
    "resolve_config",
]
