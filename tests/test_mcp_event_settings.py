"""Validate the operator's receiver and secret before accepting subscriptions."""

import base64
import json
import os
import secrets

import pytest
from cryptography.fernet import Fernet

from hivelane.adapters.mcp.event_webhook import CallbackEndpointError, EventWebhook
from hivelane.config import Settings

CHATGPT = "https://connectors.api.openai.com/webhook/mcp-events/"
CUSTOM = "https://receiver.example/events/"


@pytest.fixture
def environment(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("HIVELANE_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HIVELANE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HIVELANE_MCP_PUBLIC_URL", "https://platform.example")
    monkeypatch.setenv("HIVELANE_DELIVERY_ENABLED", "1")
    return monkeypatch


def test_events_remain_opt_in(environment):
    settings = Settings.from_environment()
    assert settings.mcp_event_callbacks == ()
    assert settings.mcp_event_key is None


def test_chatgpt_preset_accepts_first_signed_callback(environment, tmp_path):
    key = Fernet.generate_key()
    path = tmp_path / "event-key"
    path.write_bytes(key + b"\n")
    environment.setenv("HIVELANE_MCP_EVENT_RECEIVER", "chatgpt")
    environment.setenv("HIVELANE_MCP_EVENT_KEY_FILE", str(path))
    settings = Settings.from_environment()
    assert settings.mcp_event_callbacks == (CHATGPT,)
    assert settings.mcp_event_key == key.decode()
    assert key.decode() not in repr(settings)
    assert Settings.from_environment().mcp_event_key == settings.mcp_event_key

    calls = []
    secret = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()

    def receive(url, headers, body):
        calls.append(url)
        assert headers["webhook-signature"].startswith("v1,")
        return 200, json.dumps({"challenge": json.loads(body)["challenge"]}).encode()

    wire = EventWebhook(settings.mcp_event_callbacks, transport=receive)
    wire.verify("sub_1", CHATGPT + "test-route", secret)
    for url in (
        "https://connectors.api.openai.com/webhook/other/test",
        "https://connectors.api.openai.com/webhook/mcp-events-other/test",
        "https://connectors.api.openai.com.example/webhook/mcp-events/test",
        CUSTOM + "test",
    ):
        with pytest.raises(CallbackEndpointError):
            wire.verify("sub_1", url, secret)
    assert calls == [CHATGPT + "test-route"]


def test_custom_callbacks_stay_separate(environment):
    exact = "https://second.example/single"
    environment.setenv("HIVELANE_MCP_EVENT_CALLBACKS", f"{CUSTOM}, {exact}")
    environment.setenv("HIVELANE_MCP_EVENT_KEY", Fernet.generate_key().decode())
    settings = Settings.from_environment()
    assert settings.mcp_event_callbacks == (CUSTOM, exact)
    assert exact not in repr(settings)


@pytest.mark.parametrize(
    ("receiver", "callbacks"),
    [
        ("chatgpt", CUSTOM),
        ("unknown", CUSTOM),
        ("", "https://receiver.example/"),
        ("", "https://127.0.0.1/events/"),
        ("", "https://a.localhost/events/"),
        ("", "https://-invalid.example/events/"),
        ("", "https://" + "a" * 64 + ".example/events/"),
        ("", "https://receiver.example:8443/events/"),
        ("", "https://receiver.example/events/../"),
        ("", "http://receiver.example/events/"),
        ("", CUSTOM + "?token=private"),
    ],
)
def test_receiver_cannot_expand_callback_policy(environment, receiver, callbacks):
    environment.setenv("HIVELANE_MCP_EVENT_RECEIVER", receiver)
    environment.setenv("HIVELANE_MCP_EVENT_CALLBACKS", callbacks)
    environment.setenv("HIVELANE_MCP_EVENT_KEY", Fernet.generate_key().decode())
    with pytest.raises(ValueError) as exc:
        Settings.from_environment()
    assert callbacks not in str(exc.value)


@pytest.mark.parametrize(
    "missing", ["MCP_PUBLIC_URL", "DELIVERY_ENABLED", "MCP_EVENT_RECEIVER", "MCP_EVENT_KEY"]
)
def test_incomplete_event_config_fails_closed(environment, missing):
    environment.setenv("HIVELANE_MCP_EVENT_RECEIVER", "chatgpt")
    environment.setenv("HIVELANE_MCP_EVENT_KEY", Fernet.generate_key().decode())
    environment.delenv("HIVELANE_" + missing)
    with pytest.raises(ValueError, match="MCP Events"):
        Settings.from_environment()


@pytest.mark.parametrize("bad_key", [b"", b"private-value", b"\xff", b"x" * 44, b"A" * 1024])
def test_invalid_key_file_rejected_without_disclosure(environment, tmp_path, bad_key):
    path = tmp_path / "private-path"
    path.write_bytes(bad_key)
    environment.setenv("HIVELANE_MCP_EVENT_CALLBACKS", CUSTOM)
    environment.setenv("HIVELANE_MCP_EVENT_KEY_FILE", str(path))
    with pytest.raises(ValueError) as exc:
        Settings.from_environment()
    assert "private" not in str(exc.value)


def test_unreadable_file_and_ambiguous_keys_are_rejected(environment, tmp_path):
    environment.setenv("HIVELANE_MCP_EVENT_CALLBACKS", CUSTOM)
    for path in ("relative", str(tmp_path), str(tmp_path / "missing")):
        environment.setenv("HIVELANE_MCP_EVENT_KEY_FILE", path)
        with pytest.raises(ValueError, match="KEY_FILE"):
            Settings.from_environment()

    path = tmp_path / "key"
    path.write_bytes(Fernet.generate_key())
    environment.setenv("HIVELANE_MCP_EVENT_KEY_FILE", str(path))
    environment.setenv("HIVELANE_MCP_EVENT_KEY", Fernet.generate_key().decode())
    with pytest.raises(ValueError):
        Settings.from_environment()
    environment.delenv("HIVELANE_MCP_EVENT_KEY_FILE")
    environment.setenv("HIVELANE_MCP_EVENT_KEY", "private-value")
    with pytest.raises(ValueError) as exc:
        Settings.from_environment()
    assert "private" not in str(exc.value)


def test_empty_key_file_never_silently_disables_events(environment, tmp_path):
    path = tmp_path / "key"
    path.write_bytes(b"\n")
    environment.setenv("HIVELANE_MCP_EVENT_KEY_FILE", str(path))
    with pytest.raises(ValueError, match="KEY_FILE"):
        Settings.from_environment()
