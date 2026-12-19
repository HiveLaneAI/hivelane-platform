"""Drive the client extension over real Streamable HTTP with a local signed callback."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from conftest import publish_job
from test_mcp_events import PREFIX, auth, dispatcher, reply, request
from test_mcp_events import enabled as enabled
from test_mcp_http import hosted as hosted
from test_mcp_http import mcp_session
from test_session_bridge import bridge as bridge
from test_session_bridge import call


def test_sdk_subscription_lifecycle(enabled, bridge, tmp_path):
    from mcp.client.extension import advertise
    from session_bridge.subscription import EXTENSION, TaskSubscription, available

    client, people, *_ = enabled
    publish_job(client, people["bob"])
    token = auth(enabled)
    cid = request(enabled, token)
    fast = "Synthetic update before subscription"
    reply(enabled, cid, fast)
    headers_seen = []

    async def exercise(sdk):
        identity = await call(sdk, "identity")
        assert await available(sdk)
        router = bridge.SessionBridge(
            tmp_path / "routes.sqlite",
            instance="https://hivelane.test",
            account_id=identity["account_id"],
            agent_id=identity["agent_id"],
            grant="one",
            role="requester",
        )
        session_id = str(uuid4())
        router.bind(cid, session_id)
        initial = (await call(sdk, "history", conversation_id=cid))["messages"][0]["id"]
        subscription = TaskSubscription(cid, PREFIX + cid, router)

        def receive(url, headers, body):
            assert url == PREFIX + cid
            headers_seen.append(headers["webhook-id"])
            return subscription.receive(headers, body)

        worker = dispatcher(enabled, receive)
        with pytest.raises(RuntimeError):
            await subscription.refresh(sdk)
        expiry = await subscription.subscribe(sdk)
        assert expiry > datetime.now(UTC)
        assert len(headers_seen) == 1 and headers_seen[0].startswith("msg_verification_")

        async def other_connection(other):
            # The same account and Agent on a different grant must never claim this task.
            with pytest.raises(PermissionError):
                await router.catch_up(other, cid, after=initial, subscription=subscription)
            with pytest.raises(PermissionError):
                await subscription.refresh(other)

        await mcp_session(client, auth(enabled), other_connection)
        with pytest.raises(ValueError):
            await router.catch_up(sdk, cid, after=initial + 1, subscription=subscription)
        assert await router.catch_up(sdk, cid, after=initial, subscription=subscription) == 1
        assert await router.catch_up(sdk, cid, after=initial, subscription=subscription) == 0
        assert await subscription.refresh(sdk) >= expiry
        assert len(headers_seen) == 1
        reply(enabled, cid, "Another question")
        assert worker.run_once()
        assert len(headers_seen) == 2 and headers_seen[-1].startswith("msg_")
        assert not headers_seen[-1].startswith("msg_verification_")
        host = SimpleNamespace(
            turn=lambda instruction, message, session_id: SimpleNamespace(
                text=message, session_id=session_id
            )
        )
        with pytest.raises(PermissionError):
            await router.run_one(sdk, cid, host, "No subscription")
        for message in (fast, "Another question"):
            got = await router.run_one(
                sdk, cid, host, "Copy this message locally.", subscription=subscription
            )
            assert got.text == message and got.session_id == session_id
        assert await router.run_one(sdk, cid, host, "Again") is None
        reply(enabled, cid, "Queued before unsubscribe")
        assert worker.run_once()
        await subscription.unsubscribe(sdk)
        assert await router.run_one(sdk, cid, host, "Stopped", subscription=subscription) is None
        assert subscription.receive({}, b"")[0] == 410
        with pytest.raises(RuntimeError):
            await subscription.refresh(sdk)
        reply(enabled, cid, "After unsubscribe")
        assert not worker.run_once()
        assert len(headers_seen) == 3

    asyncio.run(mcp_session(client, token, exercise, extensions=[advertise(EXTENSION)]))
    other = auth(enabled, purpose="requester", manage_reply_notifications=False)
    assert not asyncio.run(mcp_session(client, other, available))


def test_native_sessions_with_signed_jobs_and_replies(enabled, bridge, tmp_path, monkeypatch):
    from events_https import loopback_https
    from test_mcp_events import NativeEvents
    from test_session_bridge import run_session_journey

    events = NativeEvents(enabled)
    with loopback_https(tmp_path, monkeypatch, events.post):
        run_session_journey(enabled, bridge, tmp_path, events=events, signed_jobs=True)
