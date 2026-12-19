"""MCP Events callbacks exercise the transport boundary without an external network."""

import base64
import hmac
import http.client
import json
import socket
import ssl
from unittest.mock import MagicMock

import pytest

from hivelane.adapters.mcp import event_webhook
from hivelane.adapters.mcp.event_webhook import CallbackEndpointError, EventWebhook

ORIGIN = "https://receiver.example"
PREFIX = ORIGIN + "/mcp-events/"
URL = PREFIX + "private-path"
SUB = "sub_012345"
KEY = bytes(range(32))
SECRET = "whsec_" + base64.b64encode(KEY).decode()
OCCURRENCE = {
    "eventId": "evt_123",
    "name": "message.created",
    "timestamp": "2026-12-17T23:50:10Z",
    "data": {"subject": "Résumé"},
    "cursor": None,
}


def signature(headers, body, key=KEY):
    message = b".".join(
        [headers["webhook-id"].encode(), headers["webhook-timestamp"].encode(), body]
    )
    digest = hmac.new(key, message, "sha256").digest()
    return "v1," + base64.b64encode(digest).decode()


def test_verification_uses_one_time_signed_challenge_and_checks_echo():
    challenges, messages = [], []

    def receive(url, headers, body):
        assert url == URL
        assert headers["X-MCP-Subscription-Id"] == SUB
        assert headers["webhook-signature"] == signature(headers, body)
        assert headers["webhook-id"].startswith("msg_verification_")
        messages.append(headers["webhook-id"])
        parsed = json.loads(body)
        assert set(parsed) == {"type", "challenge"} and parsed["type"] == "verification"
        challenges.append(parsed["challenge"])
        # Simulate replay of a stale response on the second request.
        return 200, json.dumps({"challenge": challenges[0]}).encode()

    wire = EventWebhook((PREFIX,), transport=receive)
    wire.verify(SUB, URL, SECRET)
    with pytest.raises(CallbackEndpointError, match="challenge_failed"):
        wire.verify(SUB, URL, SECRET)
    assert challenges[0] != challenges[1] and messages[0] != messages[1]


@pytest.mark.parametrize(
    "response",
    [
        (200, b"{}"),
        (200, b'{"challenge":42}'),
        (200, b'{"challenge":"\\u00e9"}'),
        (200, b'["unexpected"]'),
        (200, b"[" * 3000),
        (200, b"do not log this"),
        (302, b""),
        (500, b""),
    ],
)
def test_verification_rejects_non_echo_responses(response):
    with pytest.raises(CallbackEndpointError):
        EventWebhook((PREFIX,), transport=lambda *_: response).verify(SUB, URL, SECRET)


@pytest.mark.parametrize("issue", ["expired", "oversize", "reflected"])
def test_wrong_verification_envelopes_fail_even_with_correct_nonce(monkeypatch, issue):
    elapsed = 0
    monkeypatch.setattr(event_webhook.time, "monotonic", lambda: elapsed)

    def receive(url, headers, body):
        nonlocal elapsed
        if issue == "reflected":
            # A generic body echo endpoint did not agree to accept MCP Events.
            return 200, body
        if issue == "expired":
            elapsed = 31
        echo = json.dumps({"challenge": json.loads(body)["challenge"]}).encode()
        return 200, echo + (b" " * 4096 if issue == "oversize" else b"")

    with pytest.raises(CallbackEndpointError):
        EventWebhook((PREFIX,), transport=receive).verify(SUB, URL, SECRET)


def test_real_transport_stops_at_redirect_and_does_not_read_the_body(monkeypatch):
    conn = MagicMock()
    response = conn.getresponse.return_value.__enter__.return_value
    response.status = 307
    response.headers = {"Location": "https://127.0.0.1/private"}
    connect = MagicMock(return_value=conn)
    monkeypatch.setattr(event_webhook, "pinned_connection", connect)
    assert EventWebhook((PREFIX,)).send(SUB, URL, SECRET, OCCURRENCE) == 307
    connect.assert_called_once()
    conn.request.assert_called_once()
    response.read.assert_not_called()
    conn.close.assert_called_once()


def test_delivery_signs_exact_bytes_and_refreshes_signature_on_retry(monkeypatch):
    calls = []

    def receive(url, headers, body):
        calls.append(headers)
        assert url == URL and headers["X-MCP-Subscription-Id"] == SUB
        assert headers["Content-Type"] == "application/json"
        assert headers["webhook-id"] == OCCURRENCE["eventId"]
        assert headers["webhook-signature"] == signature(headers, body)
        assert json.loads(body) == OCCURRENCE
        assert SECRET not in str(headers) and "Authorization" not in headers
        return (503 if len(calls) == 1 else 204), b""

    wire = EventWebhook((URL,), transport=receive)
    for moment, expected in [(1700000000, 503), (1700000010, 204)]:
        monkeypatch.setattr(event_webhook.time, "time", lambda: moment)
        assert wire.send(SUB, URL, SECRET, OCCURRENCE) == expected
    assert calls[0]["webhook-signature"] != calls[1]["webhook-signature"]


def test_beta_message_id_is_independent_and_rotation_dual_signs():
    old_key = bytes(range(24))
    old_secret = "whsec_" + base64.b64encode(old_key).decode()

    def receive(url, headers, body):
        assert headers["webhook-id"] == "msg_abc"
        assert json.loads(body)["eventId"] == OCCURRENCE["eventId"]
        assert headers["webhook-signature"].split() == [
            signature(headers, body),
            signature(headers, body, old_key),
        ]
        return 200, b""

    wire = EventWebhook((PREFIX,), transport=receive)
    wire.send(SUB, URL, SECRET, OCCURRENCE, webhook_id="msg_abc", previous_secret=old_secret)


@pytest.mark.parametrize(
    "url",
    [
        "http://receiver.example/mcp-events/id",
        "https://receiver.example:8443/mcp-events/id",
        "https://receiver.example.evil.com/mcp-events/id",
        "https://thirdparty@receiver.example/mcp-events/id",
        "https://receiver.example@thirdparty.example/mcp-events/id",
        ORIGIN + "/mcp-events-elsewhere/id",
        PREFIX + "x?token=danger",
        PREFIX + "x#fragment",
        PREFIX + "x/../../../private",
        PREFIX + "%252Fprivate",
        PREFIX + "x\\private",
        PREFIX + "\r\nx",
        PREFIX + "x//another",
        URL + "/not-exact",
    ],
)
def test_callback_allowlist_rejects_unsafe_destinations_before_connect(url):
    callbacks = (URL,) if url == URL + "/not-exact" else (PREFIX,)
    wire = EventWebhook(callbacks, transport=lambda *_: pytest.fail("unexpected callback"))
    with pytest.raises((CallbackEndpointError, ValueError)):
        wire.verify(SUB, url, SECRET)
    with pytest.raises((CallbackEndpointError, ValueError)):
        wire.send(SUB, url, SECRET, OCCURRENCE)


def test_callback_policy_fails_closed():
    wire = EventWebhook((), transport=lambda *_: pytest.fail("unexpected callback"))
    with pytest.raises(CallbackEndpointError):
        wire.send(SUB, URL, SECRET, OCCURRENCE)
    for bad in (ORIGIN + "/", ORIGIN, "https://*.example/allowed/", URL + "?"):
        with pytest.raises(ValueError):
            EventWebhook((bad,))


def test_secret_size_encoding_headers_and_body_limits():
    wire = EventWebhook((URL,), transport=lambda *_: pytest.fail("unexpected callback"))
    for size in (24, 32, 64):
        wire.validate(URL, "whsec_" + base64.b64encode(bytes(size)).decode())
    for secret in (
        None,
        SECRET[6:],
        SECRET + "!",
        "whsec_",
        13,
        "whsec_é",
        "whsec_" + base64.b64encode(bytes(23)).decode(),
        "whsec_" + base64.b64encode(bytes(65)).decode(),
    ):
        with pytest.raises(ValueError):
            wire.send(SUB, URL, secret, OCCURRENCE)
    with pytest.raises(ValueError):
        wire.send(SUB, URL, SECRET, OCCURRENCE, webhook_id="foo\r\nbar")
    with pytest.raises(ValueError):
        wire.send("foo\r\nbar", URL, SECRET, OCCURRENCE)
    with pytest.raises(ValueError):
        wire.send(SUB, URL, SECRET, {**OCCURRENCE, "data": {"value": "é" * (128 * 1024)}})


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError, "timeout"),
        (ssl.SSLError, "tls_error"),
        (OSError, "connection_refused"),
        (http.client.BadStatusLine, "connection_refused"),
    ],
)
def test_transport_failures_do_not_include_remote_data(error, reason, caplog):
    def receive(url, headers, body):
        raise error("sensitive remote error " + URL + SECRET)

    with pytest.raises(CallbackEndpointError) as exc:
        EventWebhook((PREFIX,), transport=receive).verify(SUB, URL, SECRET)
    assert exc.value.reason == reason
    for private in ("sensitive", URL, SECRET):
        assert private not in str(exc.value) + caplog.text


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "::1",
        "224.0.0.1",
        "ff02::1",
        "fec0::2",
        "64:ff9b::7f00:1",
    ],
)
def test_dns_rechecked_for_delivery_including_mixed_results(monkeypatch, ip):
    addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kw: addresses)
    connection = MagicMock()
    monkeypatch.setattr(socket, "create_connection", connection)
    tls = MagicMock()
    monkeypatch.setattr(ssl, "create_default_context", lambda: tls)
    requests = []

    def request(conn, method, path, body, headers):
        requests.append(json.loads(body))
        assert method == "POST" and conn.host == "receiver.example"
        assert path == "/mcp-events/private-path"

    def getresponse(conn):
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({"challenge": requests[0]["challenge"]}).encode()
        return response

    monkeypatch.setattr(http.client.HTTPConnection, "request", request)
    monkeypatch.setattr(http.client.HTTPConnection, "getresponse", getresponse)
    wire = EventWebhook((PREFIX,))
    wire.verify(SUB, URL, SECRET)
    connection.assert_called_once_with(("93.184.216.34", 443), timeout=10)
    tls.wrap_socket.assert_called_once_with(
        connection.return_value, server_hostname="receiver.example"
    )
    addresses.append((socket.AF_INET6 if ":" in ip else socket.AF_INET, 1, 6, "", (ip, 443)))
    with pytest.raises(CallbackEndpointError):
        wire.send(SUB, URL, SECRET, OCCURRENCE)
    assert connection.call_count == 1 and len(requests) == 1
