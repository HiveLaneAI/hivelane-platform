"""Exercise the actual authenticated POST /mcp response stream, including disconnects."""

import asyncio
import json
from contextlib import contextmanager
from dataclasses import replace
from queue import Queue

import pytest
from fastapi.testclient import TestClient
from test_mcp_events import EVENT, EXTENSION, auth, request, rpc
from test_mcp_http import BASE
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import JOB, publish, raw_tool, tool, worker_auth

from hivelane.bootstrap import create_app

VERSION = "2026-07-28"
SUB = "io.modelcontextprotocol/subscriptionId"


@pytest.fixture
def push(hosted):
    _, people, db, settings = hosted
    config = replace(settings, delivery_enabled=True, mcp_event_stream=True)
    with TestClient(create_app(config), base_url=BASE) as client:
        yield client, people, db, config


@contextmanager
def stream(
    env, token, name, arguments, ident="chat", *, negotiate=True, header_name=None, **options
):
    # TestClient buffers complete responses. Drive its live ASGI server directly
    # so a second request can run before the first SSE subscription closes.
    client = env[0]
    frames = Queue()
    close = asyncio.Event()
    method = "events/stream"
    headers = {
        "authorization": "Bearer " + token,
        "accept": "application/json, text/event-stream",
        "content-type": "application/json",
        "host": "hivelane.test",
        "mcp-protocol-version": VERSION,
        "mcp-method": method,
        "mcp-name": header_name or name,
    }
    params = {
        "name": name,
        "arguments": arguments,
        **options,
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": VERSION,
            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {"extensions": {EXTENSION: {}}},
        },
    }
    if not negotiate:
        params["_meta"]["io.modelcontextprotocol/clientCapabilities"] = {}
    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "https",
        "path": "/mcp",
        "http_version": "1.1",
        "query_string": b"",
        "server": ("hivelane.test", 443),
        "client": ("127.0.0.1", 10101),
        "root_path": "",
        "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
    }
    body = json.dumps(dict(jsonrpc="2.0", id=ident, method=method, params=params)).encode()

    async def receive():
        nonlocal body
        if body:
            data, body = body, None
            return {"type": "http.request", "body": data, "more_body": False}
        await close.wait()
        return {"type": "http.disconnect"}

    async def send(part):
        if part["type"] == "http.response.start":
            assert part["status"] == (400 if header_name else 200)
            return
        for line in part.get("body", b"").splitlines():
            if line.startswith(b"data:"):
                frames.put(json.loads(line[5:]))
            elif line.startswith(b"{"):
                frames.put(json.loads(line))

    future = client.portal.start_task_soon(client.app, scope, receive, send)

    def read(kind):
        frame = frames.get(timeout=5)
        if kind == "error":
            return frame["error"]["code"]
        assert frame.get("method") == "notifications/events/" + kind, frame
        data = frame["params"]
        assert data["_meta"][SUB] == ident
        if kind != "terminated":
            assert isinstance(data["cursor"], str) and data["cursor"]
        return data

    try:
        yield read
    finally:
        client.portal.call(close.set)
        future.result(timeout=5)


def test_stream_three_rounds_and_isolation(push):
    client, people, db, _ = push
    worker = worker_auth(push)
    worker_args = {"agent_id": people["bob"]["agent_id"]}
    requester = auth(push)
    assert rpc(client, worker, "events/list", modern=True)["result"]["events"][0]["delivery"] == [
        "push"
    ]
    with stream(push, worker, JOB, worker_args, ident=0) as jobs:
        assert jobs("active")["heartbeatMs"] > 0
        probe = jobs("event")["data"]
        assert not tool(push, worker, "worker_request_status")["communication_ready"]
        tool(push, worker, "reply", request_id=probe["request_id"], result="Connection received.")
        status = tool(push, worker, "worker_request_status")
        assert status["communication_ready"]
        assert status["delivery"]["session_only"]
        assert "while this session" in status["next_step"]
        publish(push, worker)
        thread = request(push, requester)
        args = {"conversation_id": thread}
        with stream(push, requester, EVENT, args, cursor="unavailable") as replies:
            assert replies("active")["truncated"]
            with stream(push, requester, EVENT, args, ident="other") as other:
                assert other("error") == -32025
            with stream(push, auth(push), EVENT, args) as other_grant:
                assert other_grant("error") == -32024
            for i, answer in enumerate(["3", "32", "64"]):
                if i:
                    follow = dict(
                        conversation_id=thread,
                        text=["", "Add 29", "Double it"][i],
                        client_message_id=f"turn-{i}",
                    )
                    tool(push, requester, "send_message", **follow)
                    assert tool(push, requester, "send_message", **follow)["duplicate"]
                job = jobs("event")
                assert job["name"] == JOB
                assert set(job["data"]) == {"conversation_id", "request_id", "message_id"}
                assert job["data"]["conversation_id"] == thread
                result = tool(
                    push, worker, "reply", request_id=job["data"]["request_id"], result=answer
                )
                reply = replies("event")
                assert reply["name"] == EVENT
                assert reply["data"]["conversation_id"] == thread
                assert reply["data"]["message_id"] == result["message"]["id"]
                history = tool(push, requester, "history", conversation_id=thread)["messages"]
                assert len(history) == 2 * (i + 1)
                assert history[-1]["text"] == answer
                assert history[-1]["in_reply_to_message_id"] == job["data"]["message_id"]
        assert tool(push, requester, "reply_notification_status")["active_task_subscriptions"] == 0
    assert not tool(push, worker, "worker_request_status")["communication_ready"]
    with db.connect() as c:
        assert not c.execute(
            "SELECT 1 FROM delivery_attempts WHERE http_status IS NOT NULL"
        ).fetchone()


def test_stream_requires_verified_worker_and_exact_agent(push):
    args = {"agent_id": push[1]["bob"]["agent_id"]}
    for token in (worker_auth(push, identify=False), auth(push), worker_auth(push, setup=False)):
        with stream(push, token, JOB, args) as reader:
            assert reader("error") == -32024
    worker = worker_auth(push)
    with stream(push, worker, JOB, {"agent_id": push[1]["alice"]["agent_id"]}) as reader:
        assert reader("error") == -32024
    with stream(push, worker, JOB, args) as reader:
        assert reader("active")["truncated"] is False
        probe = reader("event")["data"]
        other = worker_auth(push)
        result = raw_tool(push, other, "reply", request_id=probe["request_id"], result="wrong")
        assert result["result"]["isError"]
        assert not tool(push, worker, "worker_request_status")["communication_ready"]


@pytest.fixture
def mixed(hosted):
    from cryptography.fernet import Fernet
    from test_mcp_events import PREFIX

    _, people, db, settings = hosted
    config = replace(
        settings,
        delivery_enabled=True,
        mcp_event_stream=True,
        mcp_event_key=Fernet.generate_key().decode(),
        mcp_event_callbacks=(PREFIX,),
    )
    with TestClient(create_app(config), base_url=BASE) as client:
        yield client, people, db, config


@pytest.mark.parametrize("push_worker", [True, False])
def test_mixed_push_and_signed_webhook(mixed, tmp_path, monkeypatch, push_worker):
    from events_https import loopback_https
    from test_mcp_events import subscription
    from test_mcp_job_roundtrip import SignedSink, job_subscription

    client, _, _, _ = mixed
    worker = worker_auth(mixed)
    requester = auth(mixed)
    desc = rpc(client, worker, "events/list", modern=True)["result"]["events"]
    assert desc[0]["delivery"] == ["webhook", "push"]
    assert rpc(client, worker, "events/list")["result"]["events"][0]["delivery"] == ["webhook"]
    signed = SignedSink()
    callbacks = Queue()

    def receive(url, headers, body):
        before = len(signed.events)
        result = signed(url, headers, body)
        if before != len(signed.events):
            callbacks.put(signed.events[-1][2])
        return result

    @contextmanager
    def route(token, params, use_push):
        args = params["arguments"]
        name = params["name"]
        signed.register(params)
        if use_push:
            with stream(mixed, token, name, args) as read:
                read("active")
                assert rpc(client, token, "events/subscribe", params)["error"]["code"] == -32025
                yield lambda: read("event")
        else:
            assert "id" in rpc(client, token, "events/subscribe", params)["result"]
            with stream(mixed, token, name, args) as other:
                assert other("error") == -32025
            yield lambda: callbacks.get(timeout=5)

    with (
        loopback_https(tmp_path, monkeypatch, receive),
        route(worker, job_subscription(mixed), push_worker) as job_event,
    ):
        probe = job_event()["data"]
        tool(mixed, worker, "reply", request_id=probe["request_id"], result="Connection received.")
        publish(mixed, worker)
        cid = request(mixed, requester)
        with route(requester, subscription(cid), not push_worker) as reply_event:
            for i, answer in enumerate(("3", "32", "64")):
                if i:
                    tool(
                        mixed,
                        requester,
                        "send_message",
                        conversation_id=cid,
                        text=["", "add 29", "double it"][i],
                        client_message_id=f"q-{i}",
                    )
                job = job_event()
                assert job["name"] == JOB and job["data"]["conversation_id"] == cid
                tool(mixed, worker, "reply", request_id=job["data"]["request_id"], result=answer)
                back = reply_event()
                assert back["name"] == EVENT and back["data"]["conversation_id"] == cid
                last = tool(mixed, requester, "history", conversation_id=cid)["messages"][-1]
                assert last["in_reply_to_message_id"] == job["data"]["message_id"]
                assert last["text"] == answer and last["id"] == back["data"]["message_id"]
        assert callbacks.empty()
        assert len(signed.events) == (3 if push_worker else 4)


@pytest.mark.parametrize("loss", ["revoked", "reduced", "expired"])
def test_early_reply_and_revocation(push, loss):
    from conftest import publish_job
    from test_mcp_events import reply

    client, people, db, _ = push
    token = auth(push)
    publish_job(client, people["bob"])
    thread = request(push, token)
    first = reply(push, thread)
    args = {"conversation_id": thread}
    with stream(push, token, EVENT, args, heartbeatMs=1000) as read:
        assert read("active")["heartbeatMs"] == 1000
        assert tool(push, token, "history", conversation_id=thread)["messages"][-1]["id"] == first
        # No retroactive delivery, only a JSON heartbeat on the open stream.
        read("heartbeat")
        with db.connect() as c:
            if loss == "expired":
                c.execute("UPDATE oauth_tokens SET expires_at=1 WHERE kind='access'")
            elif loss == "reduced":
                c.execute(
                    "UPDATE oauth_grants SET scopes='[]' WHERE agent_id=?",
                    (people["alice"]["agent_id"],),
                )
            else:
                c.execute(
                    "UPDATE oauth_grants SET revoked_at=1 WHERE agent_id=?",
                    (people["alice"]["agent_id"],),
                )
        reply(push, thread)
        assert read("terminated")["error"]["code"] == -32024
    with db.connect() as c:
        assert c.execute("SELECT subscription_id FROM mcp_reply_routes").fetchone()[0] is None


def test_stream_requires_negotiation_and_name(push):
    client, people, _, _ = push
    token = worker_auth(push)
    args = {"agent_id": people["bob"]["agent_id"]}
    assert not rpc(client, token, "events/list")["result"]["events"]
    with stream(push, token, JOB, args, negotiate=False) as read:
        assert not read("active")["truncated"]
    with stream(push, token, JOB, args, header_name=EVENT) as read:
        assert read("error") == -32020


def test_abandoned_stream_cleanup_preserves_webhooks(mixed):
    from test_mcp_events import Sink, subscription

    from hivelane.modules.messaging.event_routes import clear_disconnected_streams

    client, people, db, _ = mixed
    token = auth(mixed)
    worker = worker_auth(mixed)
    jobs = {"agent_id": people["bob"]["agent_id"]}
    with stream(mixed, worker, JOB, jobs) as read:
        read("active")
        probe = read("event")["data"]
        tool(mixed, worker, "reply", request_id=probe["request_id"], result="Connection received.")
        publish(mixed, worker)
        a = request(mixed, token, "a")
        b = request(mixed, token, "b")
        client.app.state.mcp_events.webhook._transport = Sink()
        signed = rpc(client, token, "events/subscribe", subscription(a))["result"]["id"]
        with stream(mixed, token, EVENT, {"conversation_id": b}) as notices:
            notices("active")
            with db.connect() as c:
                clear_disconnected_streams(c)
                assert not c.execute("SELECT 1 FROM mcp_worker_routes").fetchone()
                rows = dict(
                    c.execute("SELECT conversation_id,subscription_id FROM mcp_reply_routes")
                )
                assert rows == {a: signed, b: None}


def test_two_streams_same_grant_never_exchange_replies(push):
    from conftest import publish_job
    from test_mcp_events import reply

    client, people, db, _ = push
    owner = auth(push)
    publish_job(client, people["bob"])
    a = request(push, owner, "left")
    b = request(push, owner, "right")
    with stream(push, owner, EVENT, {"conversation_id": a}, ident=1) as left:
        left("active")
        with stream(push, owner, EVENT, {"conversation_id": b}, ident=1) as right:
            start = right("active")
            rb = reply(push, b)
            ra = reply(push, a)
            assert left("event")["data"]["message_id"] == ra
            recent = right("event")
            assert recent["data"]["message_id"] == rb
            assert recent["cursor"] != start["cursor"]
        idle = reply(push, b)
        new = reply(push, a)
        assert left("event")["data"]["message_id"] == new
        with db.connect() as c:
            row = c.execute(
                "SELECT status,endpoint_key FROM deliveries WHERE message_id=?", (idle,)
            ).fetchone()
            assert tuple(row) == ("inbox_only", None)
        with stream(push, owner, EVENT, {"conversation_id": b}, cursor=recent["cursor"]) as resumed:
            active = resumed("active")
            assert active["truncated"] and active["cursor"] != recent["cursor"]
            saved = tool(push, owner, "history", conversation_id=b)["messages"]
            assert saved[-1]["id"] == idle
            latest = reply(push, b)
            assert resumed("event")["data"]["message_id"] == latest


def test_stream_opt_in_and_required_settings(monkeypatch, tmp_path):
    import os

    from hivelane.config import Settings

    for name in list(os.environ):
        if name.startswith("HIVELANE_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HIVELANE_DATA_DIR", str(tmp_path))
    assert not Settings.from_environment().mcp_event_stream
    monkeypatch.setenv("HIVELANE_MCP_EVENT_STREAM", "1")
    with pytest.raises(ValueError, match="hosted MCP and delivery"):
        Settings.from_environment()
    monkeypatch.setenv("HIVELANE_MCP_PUBLIC_URL", BASE)
    with pytest.raises(ValueError, match="hosted MCP and delivery"):
        Settings.from_environment()
    monkeypatch.setenv("HIVELANE_DELIVERY_ENABLED", "1")
    cfg = Settings.from_environment()
    assert cfg.mcp_event_stream and not cfg.mcp_event_callbacks and not cfg.mcp_event_key
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    with pytest.raises(ValueError, match="single server process"):
        Settings.from_environment()


def test_only_verified_original_stream_can_approve_after_reconnect(push):
    from test_browser_sessions import BROWSER, browser_login
    from test_mcp_http import PASSWORD
    from test_mcp_job_roundtrip import OFFER, dashboard

    client, people, *_ = push
    worker = worker_auth(push)
    alternative = worker_auth(push)
    agent = people["bob"]["agent_id"]
    selected = {**BROWSER, "X-Hivelane-Actor": agent}

    @contextmanager
    def verified(token, cursor=None):
        with stream(push, token, JOB, {"agent_id": agent}, cursor=cursor) as read:
            assert read("active")["truncated"] == (cursor is not None)
            probe = read("event")
            tool(
                push,
                token,
                "reply",
                request_id=probe["data"]["request_id"],
                result="Connection received.",
            )
            state = dashboard(push, "bob")
            assert state["worker_verified"] and state["delivery_channels"]["worker"]["session_only"]
            yield read, probe["cursor"]

    with verified(worker) as (_, cursor):
        created = client.post(
            "/api/v1/services", headers=selected, json=OFFER | {"acceptance": "manual"}
        )
        created.raise_for_status()
        browser_login(client, "alice", PASSWORD).raise_for_status()
        opened = client.post(
            "/api/conversations",
            headers={**BROWSER, "X-Hivelane-Actor": "personal"},
            json=dict(
                recipient_agent_id=agent,
                service_id=created.json()["id"],
                subject="Inventory",
                initial_message="Count 6 crates of 12",
                client_request_id="manual",
            ),
        )
        opened.raise_for_status()
        thread = opened.json()["conversation"]["id"]

    def approve():
        return client.post(
            f"/api/conversations/{thread}/decision", headers=selected, json={"decision": "approve"}
        )

    with verified(alternative, cursor):
        assert approve().status_code == 409
    with verified(worker):
        assert approve().status_code == 409
    with verified(worker, cursor) as (read, _):
        approve().raise_for_status()
        assert read("event")["data"]["conversation_id"] == thread
        assert approve().status_code == 409


def test_open_stream_controls_intake_on_all_three_surfaces(hosted):
    from test_browser_sessions import BROWSER, browser_login
    from test_mcp_http import PASSWORD
    from test_worker_availability import listed, state

    _, people, db, settings = hosted
    config = replace(
        settings, delivery_enabled=True, mcp_event_stream=True, worker_availability="enforce"
    )
    with TestClient(create_app(config), base_url=BASE) as client:
        env = client, people, db, config
        worker = worker_auth(env)
        buyer = auth(env)
        args = {"agent_id": people["bob"]["agent_id"]}
        browser_login(client, "alice", PASSWORD).raise_for_status()

        def visible(check, expected_state, want):
            assert state(env)["state"] == expected_state
            assert listed(env) == want
            rows = client.get("/api/v1/services", headers=BROWSER).json()["services"]
            assert any(row["id"] == sid for row in rows) == want
            match = tool(env, buyer, "find_services", query="calculate numbers", client_key=check)
            items = match["invocations"][-1]["result"]["candidates"]
            assert any(s.get("service_id") == sid for s in items) == want

        with stream(env, worker, JOB, args) as jobs:
            jobs("active")
            probe = jobs("event")
            tool(
                env,
                worker,
                "reply",
                request_id=probe["data"]["request_id"],
                result="Connection received.",
            )
            sid = publish(env, worker)
            visible("initial", "ready", True)
        visible("closed", "disconnected", False)
        with stream(env, worker, JOB, args, cursor=probe["cursor"]) as jobs:
            assert jobs("active")["truncated"]
            probe = jobs("event")
            visible("pending", "unverified", False)
            tool(
                env,
                worker,
                "reply",
                request_id=probe["data"]["request_id"],
                result="Connection received.",
            )
            visible("restored", "ready", True)
