"""The native receiver only queues authenticated and scoped event identifiers."""

import base64
import hmac
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

from hivelane.adapters.mcp.event_webhook import EventWebhook

URL = "https://receiver.example/hivelane/task"
SUB = "sub_1"
KEY = bytes(range(32))
SECRET = "whsec_" + base64.b64encode(KEY).decode()
CID = "example-task"


@pytest.fixture
def receiver(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "examples"))
    from session_bridge.receiver import EventReceiver

    return EventReceiver


def occurrence(mid):
    return {
        "name": "message.created",
        "data": {"conversation_id": CID, "message_id": mid, "request_id": f"req_{mid}"},
        "eventId": f"evt_{mid}",
        "timestamp": "2026-01-20T10:15:28Z",
        "cursor": None,
    }


def signed(event, *, sid=SUB, delta=0, webhook_id="msg_123"):
    body = json.dumps(event).encode()
    stamp = str(int(time.time()) + delta)
    digest = hmac.digest(KEY, f"{webhook_id}.{stamp}.".encode() + body, "sha256")
    return {
        "content-type": "application/json",
        "webhook-id": webhook_id,
        "webhook-timestamp": stamp,
        "webhook-signature": "v1," + base64.b64encode(digest).decode(),
        "X-MCP-Subscription-Id": sid,
    }, body


def test_signed_sender_round_trip_and_late_subscribe(receiver, tmp_path):
    from session_bridge.bridge import SessionBridge

    bridge = SessionBridge(
        tmp_path / "routes.sqlite",
        instance="test",
        account_id="a",
        agent_id="b",
        grant="g",
        role="requester",
    )
    notify = Mock(wraps=bridge.notify)
    inbox = receiver(SECRET, CID, notify)
    wire = EventWebhook((URL,), transport=lambda _, h, b: inbox.receive(h, b))
    wire.verify(SUB, URL, SECRET)
    assert wire.send(SUB, URL, SECRET, occurrence(7)) == 503
    notify.assert_not_called()
    with pytest.raises(ValueError):
        inbox.activate("wrong")
    inbox.activate(SUB)
    for mid in (7, 1, 7):
        assert wire.send(SUB, URL, SECRET, occurrence(mid)) == 204
    assert [c.args for c in notify.call_args_list] == [(CID, 7), (CID, 1)]
    assert wire.send(SUB, URL, SECRET, occurrence(1), webhook_id="msg_retry") == 204
    assert notify.call_count == 2
    inbox.close()
    assert wire.send(SUB, URL, SECRET, occurrence(9)) == 410
    with pytest.raises(ValueError):
        inbox.activate(SUB)


def test_verify_before_echo_and_notify(receiver):
    notify = Mock()
    inbox = receiver(SECRET, CID, notify)
    h, b = signed({"type": "verification", "challenge": "nonce"}, webhook_id="msg_verification_1")
    assert inbox.receive(h, b + b" ") == (401, b"")
    assert inbox.receive(h, b)[0] == 200
    inbox.activate(SUB)
    for delta in (-301, 360):
        assert inbox.receive(*signed(occurrence(3), delta=delta))[0] == 401
    h, b = signed(occurrence(3))
    assert inbox.receive(h, b + b" ") == (401, b"")
    assert inbox.receive(h | {"webhook-id": "changed"}, b)[0] == 401
    assert inbox.receive(h | {"Webhook-Id": "duplicate"}, b)[0] == 401
    assert inbox.receive(h | {"content-type": "text/plain"}, b)[0] == 401
    assert inbox.receive(h | {"X-MCP-Subscription-Id": "other"}, b)[0] == 403
    assert inbox.receive(h, b"x" * (256 * 1024 + 1))[0] == 413
    notify.assert_not_called()
    h["webhook-signature"] = "v1,not-the-current-key " + h["webhook-signature"]
    assert inbox.receive(h, b)[0] == 204
    notify.assert_called_once_with(CID, 3)


def test_concurrent_retries_and_separate_subscription_keys(receiver):
    first, second = Mock(), Mock()
    a = receiver(SECRET, CID, first)
    other_secret = "whsec_" + base64.b64encode(bytes(reversed(KEY))).decode()
    b = receiver(other_secret, CID, second)
    a.activate(SUB)
    b.activate("sub_2")
    headers, body = signed(occurrence(3))
    # The subscription header is outside the signature. Distinct secrets matter.
    assert b.receive(headers | {"X-MCP-Subscription-Id": "sub_2"}, body)[0] == 401
    second.assert_not_called()
    with ThreadPoolExecutor(max_workers=4) as pool:
        attempts = [pool.submit(a.receive, headers, body) for _ in range(8)]
    assert all(attempt.result() == (204, b"") for attempt in attempts)
    first.assert_called_once_with(CID, 3)
    wire = EventWebhook((URL,), transport=lambda _, h, data: b.receive(h, data))
    assert wire.send("sub_2", URL, other_secret, occurrence(3)) == 204
    second.assert_called_once_with(CID, 3)


def test_cached_challenge_storage_retry_and_duplicate_id(receiver):
    notify = Mock(side_effect=[OSError("private"), None])
    inbox = receiver(SECRET, CID, notify)
    inbox.activate(SUB)
    assert inbox.receive(*signed(occurrence(1))) == (503, b"")
    assert inbox.receive(*signed(occurrence(1))) == (204, b"")
    assert inbox.receive(*signed(occurrence(1))) == (204, b"")
    assert notify.call_count == 2


@pytest.mark.parametrize(
    "override",
    [
        {"name": "unrelated"},
        {"cursor": "unexpected"},
        {"timestamp": "invalid"},
        {"eventId": ""},
        {"type": "unrelated"},
        {"data": {}},
        {"data": occurrence(1)["data"] | {"conversation_id": "other"}},
        {"data": occurrence(1)["data"] | {"message_id": True}},
        {"data": occurrence(1)["data"] | {"message_id": -1}},
        {"data": occurrence(1)["data"] | {"message_id": 1 << 64}},
        {"data": occurrence(1)["data"] | {"request_id": None}},
    ],
)
def test_signed_but_invalid_events_cannot_queue(receiver, override):
    notify = Mock()
    inbox = receiver(SECRET, CID, notify)
    inbox.activate(SUB)
    assert inbox.receive(*signed(occurrence(1) | override))[0] >= 400
    notify.assert_not_called()


def test_signed_jobs_are_distinct_from_task_replies(receiver):
    from session_bridge.receiver import JobReceiver

    notify = Mock()
    jobs = JobReceiver(SECRET, "agent_id", notify)
    replies = receiver(SECRET, CID, notify)
    jobs.activate(SUB)
    replies.activate(SUB)
    event = occurrence(7) | {"name": "job.requested"}
    assert jobs.receive(*signed(occurrence(7)))[0] == 400
    assert replies.receive(*signed(event))[0] == 400
    for invalid in [{"conversation_id": ""}, {"request_id": ""}, {"agent_id": "other"}]:
        bad = event | {"data": event["data"] | invalid}
        assert jobs.receive(*signed(bad))[0] == 400
    notify.assert_not_called()
    assert jobs.receive(*signed(event))[0] == 204
    assert jobs.receive(*signed(event, webhook_id="msg_retry"))[0] == 204
    notify.assert_called_once_with(CID, 7, "req_7")
