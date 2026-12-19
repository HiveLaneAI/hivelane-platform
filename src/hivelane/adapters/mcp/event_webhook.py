"""Signed MCP Events callbacks. Only the server selects the destination policy."""

import base64
import hmac
import http.client
import json
import re
import secrets
import socket
import ssl
import time
from collections.abc import Callable
from contextlib import suppress
from threading import Timer
from urllib.parse import urlsplit

from hivelane.infrastructure.http_transport import ForbiddenAddress, pinned_connection

Transport = Callable[[str, dict[str, str], bytes], tuple[int, bytes]]
_MAX_ECHO = 4096
_MAX_BODY = 256 * 1024
# A dedicated HTTPS path, with no user info, percent escapes, query or fragment.
_URL = re.compile(r"https://(?:[a-z0-9-]+\.)+[a-z0-9-]+(?::443)?/[-A-Za-z0-9._~/]+")
_HEADER_ID = re.compile(r"[-A-Za-z0-9_]{1,256}")


class CallbackEndpointError(Exception):
    """Only the category can be reported to the client."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def _check_url(url: str) -> None:
    if (
        not isinstance(url, str)
        or len(url) > 2048
        or not _URL.fullmatch(url)
        or "//" in url[8:]
        or any(segment in (".", "..") for segment in url.split("/"))
    ):
        raise ValueError("Invalid callback URL")


def _key(secret: str) -> bytes:
    if isinstance(secret, str) and secret.startswith("whsec_") and len(secret) <= 94:
        try:
            key = base64.b64decode(secret[6:], validate=True)
            if 24 <= len(key) <= 64:
                return key
        except ValueError:
            pass
    raise ValueError("Invalid signing secret")


def _post(url: str, headers: dict[str, str], body: bytes) -> tuple[int, bytes]:
    # Resolve and pin again on every attempt. HTTPConnection never follows redirects.
    target = urlsplit(url)
    connection = pinned_connection(target)
    sock = connection.sock

    def stop_io():
        # A trickle of bytes could otherwise extend the per-socket read timeout.
        with suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)

    deadline = Timer(10, stop_io)
    deadline.start()
    try:
        connection.request("POST", target.path, body=body, headers=headers)
        with connection.getresponse() as response:
            if (
                headers["webhook-id"].startswith("msg_verification_")
                and 200 <= response.status < 300
            ):
                return response.status, response.read(_MAX_ECHO + 1)
            return response.status, b""
    finally:
        deadline.cancel()
        connection.close()


class EventWebhook:
    """Allowed URLs are exact matches or dedicated path prefixes ending in '/'."""

    def __init__(self, allowed_prefixes: tuple[str, ...], *, transport: Transport | None = None):
        self._allowed = tuple(allowed_prefixes)
        for prefix in self._allowed:
            _check_url(prefix)
        self._transport = transport or _post

    def _check_destination(self, url: str) -> None:
        _check_url(url)
        if not any(url == p or (p.endswith("/") and url.startswith(p)) for p in self._allowed):
            raise CallbackEndpointError("challenge_failed")

    def validate(self, url: str, secret: str) -> None:
        _key(secret)
        self._check_destination(url)

    def verify(self, subscription_id: str, url: str, secret: str) -> None:
        """Challenge only. No event data goes to an unverified callback."""
        challenge = secrets.token_urlsafe(32)
        expires = time.monotonic() + 30
        status, response = self._signed_post(
            subscription_id,
            url,
            secret,
            "msg_verification_" + secrets.token_urlsafe(24),
            {"type": "verification", "challenge": challenge},
        )
        if time.monotonic() > expires:
            raise CallbackEndpointError("timeout")
        if not 200 <= status < 300 or len(response) > _MAX_ECHO:
            raise CallbackEndpointError("challenge_failed")
        try:
            parsed = json.loads(response)
        except (ValueError, RecursionError):
            raise CallbackEndpointError("challenge_failed") from None
        # A generic echo of the original control envelope does not demonstrate intent.
        if not isinstance(parsed, dict) or "type" in parsed:
            raise CallbackEndpointError("challenge_failed")
        echoed = parsed.get("challenge")
        if (
            not isinstance(echoed, str)
            or not echoed.isascii()
            or not hmac.compare_digest(challenge, echoed)
        ):
            raise CallbackEndpointError("challenge_failed")

    def send(
        self,
        subscription_id: str,
        url: str,
        secret: str,
        event: dict,
        *,
        webhook_id: str | None = None,
        previous_secret: str | None = None,
    ) -> int:
        """Supply a stable per-delivery ID for Beta. The OpenAI profile uses eventId."""
        if not isinstance(event.get("eventId"), str) or not event["eventId"] or "type" in event:
            raise ValueError("Invalid event occurrence")
        status, _ = self._signed_post(
            subscription_id,
            url,
            secret,
            event["eventId"] if webhook_id is None else webhook_id,
            event,
            previous_secret,
        )
        return status

    def _signed_post(
        self,
        subscription_id: str,
        url: str,
        secret: str,
        message_id: str,
        payload: dict,
        previous_secret: str | None = None,
    ) -> tuple[int, bytes]:
        self._check_destination(url)
        for identifier in (message_id, subscription_id):
            if not isinstance(identifier, str) or not _HEADER_ID.fullmatch(identifier):
                raise ValueError("Invalid webhook identifier")
        body = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
        if len(body) > _MAX_BODY:
            raise ValueError("Event exceeds 256 KiB")
        timestamp = str(int(time.time()))
        signed = f"{message_id}.{timestamp}.".encode() + body
        keys = [_key(secret)]
        if previous_secret is not None:
            keys.append(_key(previous_secret))
        signatures = [
            "v1," + base64.b64encode(hmac.digest(key, signed, "sha256")).decode() for key in keys
        ]
        headers = {
            "Content-Type": "application/json",
            "webhook-id": message_id,
            "webhook-timestamp": timestamp,
            "webhook-signature": " ".join(signatures),
            "X-MCP-Subscription-Id": subscription_id,
        }
        try:
            return self._transport(url, headers, body)
        except TimeoutError:
            raise CallbackEndpointError("timeout") from None
        except ssl.SSLError:
            raise CallbackEndpointError("tls_error") from None
        except ForbiddenAddress:
            raise CallbackEndpointError("challenge_failed") from None
        except (OSError, ValueError, http.client.HTTPException):
            raise CallbackEndpointError("connection_refused") from None
