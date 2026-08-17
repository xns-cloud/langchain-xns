"""Credential and endpoint resolution for XNS.

XNS has no shared hostname and no vendor API key: every customer runs their own
Relayer (the S3 gateway) and reaches it at a domain they control. So a config is
always ``endpoint`` + ``access_key_id`` + ``secret_access_key``.

Resolution order, highest wins, merged per field:

1. Arguments passed to the loader/store constructor.
2. Environment: ``XNS_ENDPOINT``, ``XNS_ACCESS_KEY_ID``, ``XNS_SECRET_ACCESS_KEY``,
   ``XNS_REGION``, ``XNS_PROFILE``.
3. The credentials file written by the XNS MCP server / ``xns auth login``
   (``~/.xns/credentials``, override with ``XNS_CREDENTIALS_FILE``).

Step 3 is why ``XNSLoader("my-bucket")`` works with no arguments: if the agent
that set the Relayer up already wrote credentials, there is nothing left to
configure.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

DEFAULT_CREDENTIALS_PATH = "~/.xns/credentials"
DEFAULT_REGION = "us-east-1"

#: Schema versions of ``~/.xns/credentials`` this package understands.
SUPPORTED_CREDENTIALS_VERSIONS = (1,)


class XNSConfigError(ValueError):
    """Raised when no usable XNS endpoint/credentials could be resolved."""


@dataclass(frozen=True)
class XNSConfig:
    """A resolved XNS connection.

    Args:
        endpoint: Base URL of your Relayer's S3 API, e.g.
            ``https://relayer.example.com``.
        access_key_id: S3 access key ID.
        secret_access_key: S3 secret access key.
        region: Region string sent with SigV4. XNS does not partition by
            region; the value only has to match on both ends.
        cost_center_id: Installation ID recorded by the MCP server, carried
            through for observability. Not used for authentication.
        sources: Per-field provenance (``"argument"``, ``"env"``, or a file
            path), used to make configuration errors actionable.
    """

    endpoint: str
    access_key_id: str
    secret_access_key: str
    region: str = DEFAULT_REGION
    cost_center_id: str | None = None
    sources: dict[str, str] | None = None

    def redacted(self) -> dict[str, str]:
        """Return a dict safe to log — the secret is never included."""
        return {
            "endpoint": self.endpoint,
            "access_key_id": self.access_key_id,
            "region": self.region,
        }


def credentials_path() -> Path:
    """Path to the XNS credentials file, honouring ``XNS_CREDENTIALS_FILE``."""
    raw = os.environ.get("XNS_CREDENTIALS_FILE") or DEFAULT_CREDENTIALS_PATH
    return Path(raw).expanduser()


def load_credentials_file(profile: str | None = None) -> tuple[dict[str, str], str]:
    """Read one profile out of the XNS credentials file.

    Args:
        profile: Profile name. Defaults to the file's ``active_profile``.

    Returns:
        A ``(fields, source)`` pair. ``fields`` is empty when the file is
        absent, unreadable, or does not contain the requested profile.
    """
    path = credentials_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, str(path)

    if not isinstance(raw, dict):
        return {}, str(path)

    version = raw.get("version")
    if version not in SUPPORTED_CREDENTIALS_VERSIONS:
        return {}, str(path)

    profiles = raw.get("profiles")
    if not isinstance(profiles, dict):
        return {}, str(path)

    name = profile or os.environ.get("XNS_PROFILE") or raw.get("active_profile") or "default"
    entry = profiles.get(name)
    if not isinstance(entry, dict):
        return {}, str(path)

    fields = {
        "endpoint": entry.get("endpoint"),
        "access_key_id": entry.get("access_key_id"),
        "secret_access_key": entry.get("secret_access_key"),
        "region": entry.get("region"),
        "cost_center_id": entry.get("cost_center_id"),
    }
    return {k: v for k, v in fields.items() if v}, f"{path} [{name}]"


def _from_env() -> dict[str, str]:
    env = {
        "endpoint": os.environ.get("XNS_ENDPOINT"),
        "access_key_id": os.environ.get("XNS_ACCESS_KEY_ID"),
        "secret_access_key": os.environ.get("XNS_SECRET_ACCESS_KEY"),
        "region": os.environ.get("XNS_REGION"),
    }
    return {k: v for k, v in env.items() if v}


def resolve_config(
    *,
    endpoint: str | None = None,
    access_key_id: str | None = None,
    secret_access_key: str | None = None,
    region: str | None = None,
    profile: str | None = None,
) -> XNSConfig:
    """Merge arguments, environment, and the credentials file into a config.

    Raises:
        XNSConfigError: If endpoint or either credential is still missing after
            all three layers have been consulted.
    """
    layers: list[tuple[str, dict[str, str]]] = []

    explicit = {
        "endpoint": endpoint,
        "access_key_id": access_key_id,
        "secret_access_key": secret_access_key,
        "region": region,
    }
    layers.append(("argument", {k: v for k, v in explicit.items() if v}))
    layers.append(("env", _from_env()))

    file_fields, file_source = load_credentials_file(profile)
    layers.append((file_source, file_fields))

    merged: dict[str, str] = {}
    sources: dict[str, str] = {}
    for source, fields in layers:
        for key, value in fields.items():
            if key not in merged:
                merged[key] = value
                sources[key] = source

    missing = [k for k in ("endpoint", "access_key_id", "secret_access_key") if k not in merged]
    if missing:
        raise XNSConfigError(_missing_message(missing, file_source))

    return XNSConfig(
        endpoint=merged["endpoint"].rstrip("/"),
        access_key_id=merged["access_key_id"],
        secret_access_key=merged["secret_access_key"],
        region=merged.get("region") or DEFAULT_REGION,
        cost_center_id=merged.get("cost_center_id"),
        sources=sources,
    )


def _missing_message(missing: list[str], file_source: str) -> str:
    return (
        f"XNS is not configured — missing: {', '.join(missing)}.\n"
        "\n"
        "Pick whichever is convenient:\n"
        "  1. Pass them directly:\n"
        "       XNSLoader(bucket, endpoint='https://relayer.example.com',\n"
        "                 access_key_id=..., secret_access_key=...)\n"
        "  2. Export XNS_ENDPOINT, XNS_ACCESS_KEY_ID, XNS_SECRET_ACCESS_KEY.\n"
        f"  3. Let the XNS MCP server write {file_source.split(' [')[0]} for you:\n"
        "       claude mcp add relayer -- npx @xns-cloud/relayer-mcp@latest\n"
        "     then ask the agent to set up XNS storage.\n"
        "\n"
        "Your endpoint is your own Relayer — there is no shared XNS hostname."
    )


def with_overrides(config: XNSConfig, **overrides: object) -> XNSConfig:
    """Return a copy of ``config`` with the given fields replaced."""
    return replace(config, **overrides)  # type: ignore[arg-type]
