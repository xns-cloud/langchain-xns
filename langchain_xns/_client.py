"""boto3 client construction for XNS Relayer endpoints."""

from __future__ import annotations

from typing import Any

from ._config import XNSConfig

#: XNS supports both path-style and virtual-hosted addressing. Path-style is the
#: default here because a self-hosted Relayer is frequently reached by host:port
#: or by an IP during bring-up, where virtual-hosted addressing cannot work.
DEFAULT_ADDRESSING_STYLE = "path"


def build_s3_client(
    config: XNSConfig,
    *,
    addressing_style: str = DEFAULT_ADDRESSING_STYLE,
    client_kwargs: dict[str, Any] | None = None,
) -> Any:
    """Build a boto3 S3 client pointed at an XNS Relayer.

    Args:
        config: Resolved endpoint and credentials.
        addressing_style: ``"path"`` (default) or ``"virtual"``.
        client_kwargs: Extra keyword arguments merged into
            ``boto3.client("s3", ...)``. A ``config`` key here is merged with
            the botocore config this function builds rather than replacing it.

    Returns:
        A ``boto3`` S3 client.
    """
    try:
        import boto3
        from botocore.config import Config as BotoConfig
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ImportError(
            "langchain-xns requires boto3. Install it with `pip install boto3`."
        ) from exc

    from . import __version__

    boto_config = BotoConfig(
        signature_version="s3v4",
        s3={"addressing_style": addressing_style},
        user_agent_extra=f"langchain-xns/{__version__}",
    )

    kwargs = dict(client_kwargs or {})
    caller_config = kwargs.pop("config", None)
    if caller_config is not None:
        boto_config = caller_config.merge(boto_config)

    return boto3.client(
        "s3",
        endpoint_url=config.endpoint,
        aws_access_key_id=config.access_key_id,
        aws_secret_access_key=config.secret_access_key,
        region_name=config.region,
        config=boto_config,
        **kwargs,
    )
