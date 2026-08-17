"""Credential resolution: argument > environment > credentials file."""

from __future__ import annotations

import json

import pytest

from langchain_xns import XNSConfigError, resolve_config


def write_credentials(path, **overrides):
    profile = {
        "endpoint": "http://relayer.test:9000",
        "access_key_id": "file-ak",
        "secret_access_key": "file-sk",
        "cost_center_id": "cc-123",
    }
    profile.update(overrides)
    payload = {"version": 1, "profiles": {"default": profile}, "active_profile": "default"}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_reads_credentials_file_with_no_arguments(monkeypatch, tmp_path):
    path = write_credentials(tmp_path / ".xns" / "credentials")
    monkeypatch.setenv("XNS_CREDENTIALS_FILE", str(path))

    config = resolve_config()

    assert config.endpoint == "http://relayer.test:9000"
    assert config.access_key_id == "file-ak"
    assert config.secret_access_key == "file-sk"
    assert config.cost_center_id == "cc-123"
    assert config.region == "us-east-1"


def test_environment_beats_file(monkeypatch, tmp_path):
    path = write_credentials(tmp_path / ".xns" / "credentials")
    monkeypatch.setenv("XNS_CREDENTIALS_FILE", str(path))
    monkeypatch.setenv("XNS_ENDPOINT", "https://env.example.com")

    config = resolve_config()

    assert config.endpoint == "https://env.example.com"
    # Unset env fields still fall through to the file.
    assert config.access_key_id == "file-ak"
    assert config.sources["endpoint"] == "env"
    assert config.sources["access_key_id"].startswith(str(path))


def test_arguments_beat_everything(monkeypatch, tmp_path):
    path = write_credentials(tmp_path / ".xns" / "credentials")
    monkeypatch.setenv("XNS_CREDENTIALS_FILE", str(path))
    monkeypatch.setenv("XNS_ENDPOINT", "https://env.example.com")

    config = resolve_config(endpoint="https://arg.example.com/")

    assert config.endpoint == "https://arg.example.com"  # trailing slash stripped
    assert config.sources["endpoint"] == "argument"


def test_named_profile_is_selected(monkeypatch, tmp_path):
    path = tmp_path / "credentials"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "active_profile": "default",
                "profiles": {
                    "default": {
                        "endpoint": "https://a.example.com",
                        "access_key_id": "a",
                        "secret_access_key": "a",
                    },
                    "staging": {
                        "endpoint": "https://b.example.com",
                        "access_key_id": "b",
                        "secret_access_key": "b",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("XNS_CREDENTIALS_FILE", str(path))

    assert resolve_config(profile="staging").endpoint == "https://b.example.com"


def test_unknown_schema_version_is_ignored(monkeypatch, tmp_path):
    path = tmp_path / "credentials"
    path.write_text(json.dumps({"version": 99, "profiles": {"default": {}}}), encoding="utf-8")
    monkeypatch.setenv("XNS_CREDENTIALS_FILE", str(path))

    with pytest.raises(XNSConfigError):
        resolve_config()


def test_missing_config_names_the_missing_fields_and_the_mcp_path():
    with pytest.raises(XNSConfigError) as excinfo:
        resolve_config()

    message = str(excinfo.value)
    assert "endpoint" in message
    assert "access_key_id" in message
    assert "@xns-cloud/relayer-mcp" in message
    assert "no shared XNS hostname" in message


def test_redacted_never_exposes_the_secret(monkeypatch, tmp_path):
    path = write_credentials(tmp_path / "credentials")
    monkeypatch.setenv("XNS_CREDENTIALS_FILE", str(path))

    redacted = resolve_config().redacted()

    assert "file-sk" not in json.dumps(redacted)
    assert redacted["access_key_id"] == "file-ak"
