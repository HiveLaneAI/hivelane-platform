"""Verify callbacks for one local Hivelane task or Worker subscription.

Give each instance a fresh independent signing secret. Forward HTTPS POSTs with
the original bytes. Call activate only from the authenticated subscribe response.
This example neither opens a listener nor starts a model on the callback thread.
"""

import base64
import hmac
import json
import re
import sqlite3
import time
from collections.abc import Callable, Mapping
from datetime import datetime
from threading import Lock

_IDENTIFIER = re.compile(r"[-A-Za-z0-9_]{1,256}")


def _verified(key, headers, body):
    fields = {}
    for name, value in headers.items():
        name = name.lower()
        if name in fields or not isinstance(value, str):
            return None
        fields[name] = value
    sid = fields.get("x-mcp-subscription-id", "")
    wid = fields.get("webhook-id", "")
    stamp = fields.get("webhook-timestamp", "")
    signatures = fields.get("webhook-signature", "")
    if (
        fields.get("content-type", "").partition(";")[0].strip().lower() != "application/json"
        or not _IDENTIFIER.fullmatch(sid)
        or not _IDENTIFIER.fullmatch(wid)
        or not re.fullmatch("[0-9]{1,12}", stamp)
        or abs(int(time.time()) - int(stamp)) > 300
        or not signatures.isascii()
        or len(signatures) > 4096
    ):
        return None
    payload = f"{wid}.{stamp}.".encode() + body
    digest = hmac.digest(key, payload, "sha256")
    expected = "v1," + base64.b64encode(digest).decode()
    if not any(hmac.compare_digest(expected, sig) for sig in signatures.split(" ")):
        return None
    return sid, wid


def _message(event, target, *, jobs):
    data = event["data"]
    mid, eid = data["message_id"], event["eventId"]
    if (
        event["name"] != ("job.requested" if jobs else "message.created")
        or set(data) != {"conversation_id", "message_id", "request_id"}
        or event["cursor"] is not None
        or datetime.fromisoformat(event["timestamp"]).tzinfo is None
        or not isinstance(eid, str)
        or not 0 < len(eid) <= 512
        or not isinstance(data["conversation_id"], str)
        or not _IDENTIFIER.fullmatch(data["conversation_id"])
        or (not jobs and data["conversation_id"] != target)
        or type(mid) is not int
        or not 0 < mid < 2**63
        or not isinstance(data["request_id"], str)
        or not _IDENTIFIER.fullmatch(data["request_id"])
    ):
        raise ValueError("Unexpected event.")
    return mid, eid


class _SignedReceiver:
    """One verified subscription queues only IDs. The bridge rechecks access by MCP."""

    def __init__(self, secret: str, target: str, notify: Callable):
        if not isinstance(secret, str) or not secret.startswith("whsec_") or len(secret) > 94:
            raise ValueError("Invalid signing secret.")
        self._key = base64.b64decode(secret[6:], validate=True)
        if not 24 <= len(self._key) <= 64 or not isinstance(target, str) or not target:
            raise ValueError("Missing signing key or subscription target.")
        self._target = target
        self._notify = notify
        self._subscription = None
        self._active = False
        self._lock = Lock()
        self._seen = {}

    def activate(self, subscription_id: str):
        """A cached endpoint may skip the challenge. Never bind to a new subscription."""
        with self._lock:
            if (
                not self._key
                or not isinstance(subscription_id, str)
                or not _IDENTIFIER.fullmatch(subscription_id)
                or self._subscription not in (None, subscription_id)
            ):
                raise ValueError("Unexpected subscription.")
            self._subscription = subscription_id
            self._active = True

    def close(self):
        with self._lock:
            self._key = None
            self._seen.clear()

    def receive(self, headers: Mapping[str, str], body: bytes) -> tuple[int, bytes]:
        if len(body) > 256 * 1024:
            return 413, b""
        with self._lock:
            if self._key is None:
                return 410, b""
            verified = _verified(self._key, headers, body)
            if not verified:
                return 401, b""
            sid, wid = verified
            if self._subscription not in (None, sid):
                return 403, b""
            try:
                event = json.loads(body.decode("utf-8"))
                if not isinstance(event, dict):
                    return 400, b""
                if "type" in event:
                    challenge = event.get("challenge")
                    if (
                        event["type"] != "verification"
                        or set(event) != {"type", "challenge"}
                        or not wid.startswith("msg_verification_")
                        or not isinstance(challenge, str)
                        or not 0 < len(challenge) <= 512
                    ):
                        return 400, b""
                    self._subscription = sid
                    return 200, json.dumps({"challenge": challenge}).encode()
                if not self._active:
                    return 503, b""
                mid, eid = _message(event, self._target, jobs=self._jobs)
                # Bound the retry cache. SessionBridge also deduplicates durably by message ID.
                keys = (("webhook", wid), ("event", eid))
                if not any(k in self._seen for k in keys):
                    if self._jobs:
                        data = event["data"]
                        self._notify(data["conversation_id"], mid, data["request_id"])
                    else:
                        self._notify(self._target, mid)
                    self._seen.update(dict.fromkeys(keys))
                    while len(self._seen) > 2048:
                        self._seen.pop(next(iter(self._seen)))
                return 204, b""
            except (KeyError, TypeError, ValueError, RecursionError):
                return 400, b""
            except (OSError, sqlite3.Error):
                return 503, b""


class EventReceiver(_SignedReceiver):
    """Queue replies only for the task named in the subscription."""

    _jobs = False

    def __init__(self, secret: str, conversation_id: str, notify: Callable[[str, int], None]):
        super().__init__(secret, conversation_id, notify)


class JobReceiver(_SignedReceiver):
    """One Agent receives new conversations. Verify each recipient over MCP before use."""

    _jobs = True

    def __init__(self, secret: str, agent_id: str, notify: Callable[[str, int, str], None]):
        super().__init__(secret, agent_id, notify)
