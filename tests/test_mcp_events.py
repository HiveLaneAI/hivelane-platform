"""Conversation-scoped event subscriptions on the authenticated Streamable HTTP endpoint."""

import asyncio
import base64
import json
import secrets
import time
from dataclasses import replace
from datetime import datetime
from threading import Event

import pytest
from conftest import publish_job
from cryptography.fernet import Fernet
from events_https import loopback_https
from fastapi.testclient import TestClient
from test_endpoints import KEY_B, URL_B
from test_mcp_http import BASE, mcp_session, tokens
from test_mcp_http import hosted as hosted
from test_session_bridge import bridge as bridge
from test_session_bridge import run_session_journey

from hivelane.bootstrap import create_app
from hivelane.delivery import DeliveryWorker

PREFIX = "https://receiver.example.com/mcp-events/"
EVENT = "message.created"
EXTENSION = "io.modelcontextprotocol/events"


@pytest.fixture
def enabled(hosted, monkeypatch):
    _, people, db, settings = hosted
    config = replace(
        settings,
        delivery_enabled=True,
        mcp_event_callbacks=(PREFIX,),
        mcp_event_key=Fernet.generate_key().decode(),
    )

    async def idle(self, stopped):
        await stopped.wait()

    monkeypatch.setattr(DeliveryWorker, "run", idle)
    app = create_app(config)
    with TestClient(app, base_url=BASE) as client:
        yield client, people, db, config


def rpc(
    client,
    token,
    method,
    params=None,
    *,
    modern=False,
    status=200,
    header_name=None,
    client_extensions=None,
):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}
    params = dict(params or {})
    if modern:
        headers.update({"Mcp-Method": method, "MCP-Protocol-Version": "2026-07-28"})
        if "name" in params:
            headers["Mcp-Name"] = header_name or params["name"]
        params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "example", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {
                "extensions": {EXTENSION: {}} if client_extensions is None else client_extensions
            },
        }
    result = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )
    assert result.status_code == status, result.text
    return result.json()


def auth(env, username="alice", **options):
    client, people, *_ = env
    if not options:
        options = {"purpose": "requester", "manage_reply_notifications": True}
    return tokens(client, people, username, **options)[1]["access_token"]


def request(env, token, key="job", *, events=True, denied=False):
    client, people, *_ = env

    async def start(sdk):
        found = await sdk.call_tool(
            "find_services", {"query": "calculate numbers", "client_key": key}
        )
        match = found.structured_content
        run = match["invocations"][-1]
        candidate = run["result"]["candidates"][0]
        result = await sdk.call_tool(
            "contact",
            {
                "session_id": match["session"]["id"],
                "invocation_id": run["id"],
                "recipient_agent_id": candidate["agent_id"],
                "service_id": candidate["service_id"],
                "subject": "Review",
                "client_request_id": key,
                "initial_message": "One plus two",
                **({"reply_delivery": "events"} if events else {}),
            },
        )
        if denied:
            assert result.is_error
            return None
        assert not result.is_error, result.content
        return result.structured_content["conversation"]["id"]

    return asyncio.run(mcp_session(client, token, start))


def subscription(thread):
    return {
        "name": EVENT,
        "arguments": {"conversation_id": thread},
        "delivery": {
            "mode": "webhook",
            "url": PREFIX + thread,
            "secret": "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode(),
        },
        "cursor": None,
    }


def stop(params):
    return {
        "name": EVENT,
        "arguments": params["arguments"],
        "delivery": {"mode": "webhook", "url": params["delivery"]["url"]},
    }


def reply(env, thread, text="private reply"):
    client, people, *_ = env
    result = client.post(
        f"/api/conversations/{thread}/messages",
        headers=people["bob"]["owner"],
        json={"text": text, "client_message_id": secrets.token_hex(8)},
    )
    result.raise_for_status()
    return result.json()["id"]


class Sink:
    def __init__(self):
        self.challenges = []
        self.events = []
        self.status = 202

    def __call__(self, url, headers, body):
        event = json.loads(body)
        if event.get("type") == "verification":
            self.challenges.append(url)
            return 200, json.dumps({"challenge": event["challenge"]}).encode()
        self.events.append((url, headers, event))
        return self.status, b""


def dispatcher(env, sink=None):
    client, _, db, _ = env
    events = client.app.state.mcp_events
    if sink is not None:
        events.webhook._transport = sink

    def reject(*args):
        pytest.fail("Unexpected fallback to the shared Agent routine")

    return DeliveryWorker(db, client.app.state.endpoints.path, reject, events=events)


def test_discovery_and_grant_bound_subscriptions(enabled):
    client, people, db, config = enabled
    sink = Sink()
    dispatcher(enabled, sink)
    token = auth(enabled)
    init = rpc(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "clientInfo": {"name": "test", "version": "1"},
            "capabilities": {},
        },
    )
    assert init["result"]["capabilities"]["events"] == {}
    modern = rpc(client, token, "server/discover", modern=True)["result"]
    assert modern["capabilities"]["extensions"][EXTENSION] == {}
    assert modern["capabilities"]["events"] == {}
    identity = rpc(client, token, "tools/call", {"name": "identity", "arguments": {}})
    assert identity["result"]["structuredContent"]["reply_delivery_options"] == [
        "routine",
        "events",
    ]
    info = rpc(client, token, "events/list")["result"]["events"]
    assert [event["name"] for event in info] == [EVENT]
    assert info[0]["inputSchema"]["required"] == ["conversation_id"]
    publish_job(client, people["bob"])
    thread = request(enabled, token)
    params = subscription(thread)
    other = auth(enabled)
    no_consent = auth(enabled, purpose="requester")
    identity = rpc(client, no_consent, "tools/call", {"name": "identity", "arguments": {}})
    assert "reply_delivery_options" not in identity["result"]["structuredContent"]
    assert rpc(client, no_consent, "events/list")["result"]["events"] == []
    for invalid in [other, auth(enabled, "bob"), auth(enabled, "charlie"), no_consent]:
        assert rpc(client, invalid, "events/subscribe", params)["error"]["code"] == -32024
    assert not sink.challenges
    result = rpc(client, token, "events/subscribe", params)["result"]
    assert result["id"] and result["refreshBefore"] and result["cursor"] is None
    assert len(sink.challenges) == 1
    assert rpc(client, token, "events/subscribe", params)["result"]["id"] == result["id"]
    assert len(sink.challenges) == 1
    hijack = subscription(thread)
    hijack["delivery"]["url"] += "-other"
    assert rpc(client, token, "events/subscribe", hijack)["error"]["code"] == -32025
    with db.connect() as c:
        dump = "\n".join(c.iterdump())
    for value in (params["delivery"]["secret"], params["delivery"]["url"], config.mcp_event_key):
        assert value not in dump
    assert "error" in rpc(client, other, "events/unsubscribe", stop(params))
    assert rpc(client, token, "events/unsubscribe", stop(params))["result"] == {}
    assert rpc(client, token, "events/unsubscribe", stop(params))["result"] == {}


def test_two_chats_signed_replies_and_web_history(enabled):
    client, people, db, _ = enabled
    sink = Sink()
    worker = dispatcher(enabled, sink)
    token = auth(enabled)
    client.app.state.endpoints.save("reply:" + people["alice"]["agent_id"], URL_B, KEY_B, True)
    publish_job(client, people["bob"])
    first, second = [request(enabled, token, key) for key in ("a", "b")]
    params = [subscription(cid) for cid in (first, second)]
    # A fast reply before subscription must stay in this conversation only.
    reply(enabled, first, "fast")
    assert not worker.run_once()
    for i, p in enumerate(params):
        assert "result" in rpc(client, token, "events/subscribe", p, modern=bool(i))
    for cid in [second, first]:
        message = reply(enabled, cid)
        assert worker.run_once()
        url, headers, event = sink.events[-1]
        assert url == PREFIX + cid and event["name"] == EVENT and event["cursor"] is None
        assert (event["eventId"] == headers["webhook-id"]) == (cid == first)
        assert set(event["data"]) == {"conversation_id", "message_id", "request_id"}
        assert event["data"]["conversation_id"] == cid and event["data"]["message_id"] == message
        assert "private reply" not in json.dumps(event)
        path = f"/api/conversations/{cid}/messages"
        assert client.get(path, headers=people["charlie"]["owner"]).status_code == 404
        assert (
            client.get(path, headers=people["alice"]["owner"]).json()["messages"][-1]["id"]
            == message
        )
    assert not worker.run_once() and len(sink.events) == 2
    with db.connect() as c:
        assert [
            r[0]
            for r in c.execute(
                "SELECT status FROM deliveries WHERE recipient_id=? ORDER BY message_id",
                (people["alice"]["agent_id"],),
            )
        ] == ["inbox_only", "accepted", "accepted"]


class NativeEvents:
    contact_options = {"reply_delivery": "events"}

    def __init__(self, env):
        self.receivers = {}
        self.delivered = []
        self.worker = dispatcher(env)

    def post(self, url, headers, body):
        cid = url.removeprefix(PREFIX)
        receiver = self.receivers[cid]
        status, content = receiver.receive(headers, body)
        if status == 204:
            self.delivered.append(cid)
            assert receiver.receive(headers, body) == (204, b"")
        return status, content

    async def subscribe(self, cid, bridge, sdk):
        from session_bridge.subscription import TaskSubscription

        receiver = TaskSubscription(cid, PREFIX + cid, bridge)
        self.receivers[cid] = receiver
        await receiver.subscribe(sdk)

    async def receive(self, cid):
        assert await asyncio.to_thread(self.worker.run_once)
        assert self.delivered.pop() == cid


def test_native_sessions_with_signed_events(enabled, bridge, tmp_path, monkeypatch):
    events = NativeEvents(enabled)
    with loopback_https(tmp_path, monkeypatch, events.post):
        run_session_journey(enabled, bridge, tmp_path, events=events)


def test_events_disabled_by_default(hosted):
    client, people, *_ = hosted
    token = auth(hosted)
    init = rpc(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "clientInfo": {"name": "old", "version": "1"},
            "capabilities": {},
        },
    )
    assert "events" not in init["result"]["capabilities"]
    tools = rpc(client, token, "tools/list")["result"]["tools"]
    contact = next(tool for tool in tools if tool["name"] == "contact")
    assert "reply_delivery" not in contact["inputSchema"]["properties"]
    assert rpc(client, token, "events/list")["error"]["code"] == -32601
    assert client.app.state.mcp_events is None
    with pytest.raises(ValueError):
        replace(hosted[-1], mcp_event_callbacks=(PREFIX,))


def test_invalid_callback_never_installs_or_leaks_credentials(enabled, caplog):
    client, people, db, _ = enabled
    token = auth(enabled)
    publish_job(client, people["bob"])
    thread = request(enabled, token)
    params = subscription(thread)

    def no_echo(url, headers, body):
        return 200, b'{"challenge":"wrong"}'

    dispatcher(enabled, no_echo)
    for modern, code in [(False, -32015), (True, -32027)]:
        result = rpc(client, token, "events/subscribe", params, modern=modern)
        assert result["error"]["code"] == code
        assert result["error"]["data"]["reason"] == "challenge_failed"
    for invalid in (
        {"delivery": params["delivery"] | {"secret": "bad"}},
        {"delivery": params["delivery"] | {"url": "http://127.0.0.1/unsafe"}},
        {"arguments": {"conversation_id": thread, "agent_id": "other"}},
        {"id": "untrusted"},
        {"ttlMs": "3600"},
    ):
        result = rpc(client, token, "events/subscribe", params | invalid)
        assert result["error"]["code"] == -32602
        assert params["delivery"]["secret"] not in json.dumps(result)
    assert params["delivery"]["secret"] not in caplog.text
    with db.connect() as c:
        assert c.execute("SELECT sealed_target FROM mcp_reply_routes").fetchone()[0] is None


def test_refresh_rotation_restart_and_bounded_retries(enabled):
    client, people, db, config = enabled
    sink = Sink()
    dispatcher(enabled, sink)
    token = auth(enabled)
    publish_job(client, people["bob"])
    cid = request(enabled, token)
    params = subscription(cid)
    response = rpc(client, token, "events/subscribe", params | {"ttlMs": 90000})
    sub = response["result"]
    remaining = datetime.fromisoformat(sub["refreshBefore"]).timestamp() - time.time()
    assert 80 < remaining <= 90 and sub["truncated"] is False
    reply(enabled, cid)
    with TestClient(create_app(config), base_url=BASE) as restarted:
        worker = dispatcher((restarted, people, db, config), sink)
        # Persisted key and route survive restart, including an undelivered reply.
        sink.status = 503
        assert worker.run_once()
        assert not worker.run_once()
        rotated = subscription(cid)
        new = rpc(
            restarted, token, "events/subscribe", rotated | {"ttlMs": None, "cursor": "stale"}
        )
        assert new["result"]["id"] == sub["id"] and new["result"]["truncated"]
        assert new["result"]["refreshBefore"] > sub["refreshBefore"]
        for _ in range(2):
            with db.connect() as c:
                c.execute("UPDATE deliveries SET next_attempt_at=0")
            assert worker.run_once()
        with db.connect() as c:
            assert tuple(
                c.execute(
                    "SELECT status,attempts FROM deliveries WHERE recipient_id=?",
                    (people["alice"]["agent_id"],),
                ).fetchone()
            ) == ("failed", 3)
            c.execute("UPDATE mcp_reply_routes SET rotate_until=1")
        assert not worker.run_once()
        assert len(sink.events) == 3 and len(sink.challenges) == 1
        assert len({x[1]["webhook-id"] for x in sink.events}) == 1
        assert [len(x[1]["webhook-signature"].split()) for x in sink.events] == [1, 2, 2]
        for status in (410, 413):
            sink.status = status
            reply(enabled, cid)
            assert worker.run_once()
            assert len(sink.events[-1][1]["webhook-signature"].split()) == 1
            with db.connect() as c:
                assert tuple(
                    c.execute(
                        "SELECT status,attempts FROM deliveries ORDER BY message_id DESC LIMIT 1"
                    ).fetchone()
                ) == ("failed", 1)


@pytest.mark.parametrize(
    "case", ("revoke", "expire", "role", "unsubscribe", "close", "replace", "withdraw")
)
def test_stop_delivery_without_agent_fallback(enabled, case):
    client, people, db, _ = enabled
    sink = Sink()
    worker = dispatcher(enabled, sink)
    token = auth(enabled)
    client.app.state.endpoints.save("reply:" + people["alice"]["agent_id"], URL_B, KEY_B, True)
    service = publish_job(client, people["bob"])
    cid = request(enabled, token)
    params = subscription(cid)
    original = rpc(client, token, "events/subscribe", params)["result"]["id"]
    reply(enabled, cid)
    if case == "revoke":
        client.app.state.oauth.revoke_token(token)
    elif case == "expire":
        with db.connect() as c:
            c.execute("UPDATE mcp_reply_routes SET expires_at=1")
    elif case == "role":
        with db.connect() as c:
            c.execute("UPDATE oauth_grants SET setup_purpose='worker'")
    elif case == "close":
        client.app.state.messaging.decide(people["alice"]["agent_id"], cid, "complete")
    elif case == "withdraw":
        client.put(
            f"/api/v1/services/{service}",
            headers=people["bob"]["owner"],
            json={
                "name": "Calculation",
                "description": "Calculate numbers",
                "tags": ["math"],
                "active": False,
            },
        ).raise_for_status()
    else:
        assert rpc(client, token, "events/unsubscribe", stop(params))["result"] == {}
        if case == "replace":
            assert rpc(client, token, "events/subscribe", params)["result"]["id"] == original
    assert not worker.run_once() and not sink.events
    with db.connect() as c:
        assert (
            c.execute("SELECT status FROM deliveries ORDER BY message_id DESC LIMIT 1").fetchone()[
                0
            ]
            == "expired"
        )
        if case != "replace":
            assert c.execute("SELECT sealed_target FROM mcp_reply_routes").fetchone()[0] is None
    if case not in {"replace", "close", "withdraw"}:
        reply(enabled, cid)
        assert not worker.run_once() and not sink.events


def test_revoke_during_verification_prevents_installation(enabled):
    client, people, db, _ = enabled
    token = auth(enabled)
    publish_job(client, people["bob"])
    cid = request(enabled, token)

    def revoke(url, headers, body):
        client.app.state.oauth.revoke_token(token)
        return 200, json.dumps({"challenge": json.loads(body)["challenge"]}).encode()

    dispatcher(enabled, revoke)
    assert rpc(client, token, "events/subscribe", subscription(cid))["error"]["code"] == -32024
    with db.connect() as c:
        assert not c.execute(
            "SELECT 1 FROM mcp_reply_routes WHERE sealed_target IS NOT NULL"
        ).fetchone()


def test_reservation_requires_consent_and_rolls_back_contact(enabled):
    client, people, db, _ = enabled
    publish_job(client, people["bob"])
    token = auth(enabled, purpose="requester", manage_reply_notifications=False)
    request(enabled, token, denied=True)
    with db.connect() as c:
        for table in (
            "conversations",
            "messages",
            "deliveries",
            "matching_contacts",
            "mcp_reply_routes",
        ):
            assert not c.execute(f"SELECT 1 FROM {table}").fetchone()
    # The same client request ID is still usable with normal delivery.
    assert request(enabled, token, events=False)


def test_cannot_redirect_routine(enabled):
    client, people, db, _ = enabled
    publish_job(client, people["bob"])
    token = auth(enabled)
    client.app.state.endpoints.save("reply:" + people["alice"]["agent_id"], URL_B, KEY_B, True)
    sink = Sink()
    dispatcher(enabled, sink)
    cid = request(enabled, token, events=False)
    request(enabled, token, events=True, denied=True)
    assert rpc(client, token, "events/subscribe", subscription(cid))["error"]["code"] == -32024
    assert not sink.challenges
    delivered = []
    worker = DeliveryWorker(
        db, client.app.state.endpoints.path, lambda url, key, event: delivered.append(event) or 200
    )
    reply(enabled, cid)
    assert worker.run_once() and delivered[0]["conversation_id"] == cid
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM mcp_reply_routes").fetchone()


@pytest.mark.parametrize("expired", [False, True])
def test_unsubscribe_during_first_challenge_wins(enabled, expired):
    client, people, db, _ = enabled
    token = auth(enabled)
    publish_job(client, people["bob"])
    cid = request(enabled, token)
    params = subscription(cid)
    if expired:
        dispatcher(enabled, Sink())
        assert "result" in rpc(client, token, "events/subscribe", params)
        with db.connect() as c:
            c.execute("UPDATE mcp_reply_routes SET expires_at=1")
        params["delivery"]["url"] += "-replacement"

    def stop_before_echo(url, headers, body):
        # Simulate the host abandoning setup while the first callback is in flight.
        rpc(client, token, "events/unsubscribe", stop(params))
        return 200, json.dumps({"challenge": json.loads(body)["challenge"]}).encode()

    dispatcher(enabled, stop_before_echo)
    assert rpc(client, token, "events/subscribe", params)["error"]["code"] == -32024
    with db.connect() as c:
        assert not c.execute(
            "SELECT 1 FROM mcp_reply_routes WHERE sealed_target IS NOT NULL"
        ).fetchone()


def test_modern_name_header_and_webhook_retry_id(enabled):
    client, people, db, _ = enabled
    sink = Sink()
    worker = dispatcher(enabled, sink)
    token = auth(enabled)
    publish_job(client, people["bob"])
    params = subscription(request(enabled, token))
    rpc(client, token, "events/subscribe", params, modern=True, header_name="other", status=400)
    assert not sink.challenges
    result = rpc(client, token, "events/subscribe", params, modern=True)
    reply(enabled, params["arguments"]["conversation_id"])
    sink.status = 425
    assert worker.run_once()
    refreshed = rpc(client, token, "events/subscribe", params)
    assert refreshed["result"]["id"] == result["result"]["id"]
    with db.connect() as c:
        c.execute("UPDATE deliveries SET next_attempt_at=0")
    sink.status = 204
    assert worker.run_once()
    assert sink.events[0][1]["webhook-id"] == sink.events[1][1]["webhook-id"]
    assert sink.events[0][2] == sink.events[1][2]


def test_background_dispatch_after_reply(hosted, bridge):
    """Use the real lifespan worker and verify the callback without polling the outbox."""
    from session_bridge.receiver import EventReceiver

    _, people, db, settings = hosted
    config = replace(
        settings,
        delivery_enabled=True,
        mcp_event_callbacks=(PREFIX,),
        mcp_event_key=Fernet.generate_key().decode(),
    )
    app = create_app(config)
    received = []
    arrived = Event()

    def notify(cid, mid):
        received.append((cid, mid))
        arrived.set()

    with TestClient(app, base_url=BASE) as client:
        env = client, people, db, config
        token = auth(env)
        publish_job(client, people["bob"])
        cid = request(env, token)
        params = subscription(cid)
        receiver = EventReceiver(params["delivery"]["secret"], cid, notify)
        app.state.mcp_events.webhook._transport = lambda url, headers, body: receiver.receive(
            headers, body
        )
        result = rpc(client, token, "events/subscribe", params)
        receiver.activate(result["result"]["id"])
        mid = reply(env, cid)
        assert arrived.wait(timeout=8)
        assert received == [(cid, mid)]


def test_invalid_routine_store_does_not_block_events(enabled):
    client, people, db, _ = enabled
    publish_job(client, people["bob"])
    token = auth(enabled)
    store = client.app.state.endpoints
    store.save("reply:" + people["alice"]["agent_id"], URL_B, KEY_B, True)
    sink = Sink()
    worker = dispatcher(enabled, sink)
    ordinary = request(enabled, token, "routine", events=False)
    reserved = request(enabled, token, "event")
    assert "result" in rpc(client, token, "events/subscribe", subscription(reserved))
    waiting = reply(enabled, ordinary)
    signed = reply(enabled, reserved)
    previous = store.path.read_bytes()
    store.path.write_bytes(b"invalid")
    assert worker.run_once()
    assert [event["data"]["message_id"] for _, _, event in sink.events] == [signed]
    with db.connect() as c:
        pending = c.execute("SELECT * FROM deliveries WHERE message_id=?", (waiting,)).fetchone()
        assert pending["status"] == "pending" and pending["attempts"] == 0
        assert pending["next_attempt_at"] > time.time()
        c.execute("UPDATE deliveries SET next_attempt_at=0 WHERE message_id=?", (waiting,))
    store.path.write_bytes(previous)
    delivered = []
    worker.sender = lambda url, key, event: delivered.append(event["message_id"]) or 200
    assert worker.run_once() and delivered == [waiting]
