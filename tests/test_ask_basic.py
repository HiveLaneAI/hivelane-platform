"""Single-tool requester reads on the HTTP transport with real grants and task accounting."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_agent_turn_billing import REPLY, THREADS, inbox, page, wallet
from test_browser_sessions import BROWSER, browser_login
from test_mcp_ask_for_help import ASK, BRIEF, rejected
from test_mcp_ask_for_help import single as single
from test_mcp_events import EVENT, PREFIX, Sink, auth, dispatcher, rpc, stop, subscription
from test_mcp_http import BASE, PASSWORD
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import raw_tool, tool
from test_mcp_stream import stream
from test_worker_authorization import publish

from hivelane.adapters.mcp import ask_for_help, waiting
from hivelane.bootstrap import create_app


@pytest.fixture
def basic(hosted):
    _, people, db, settings = hosted
    config = replace(settings, mcp_ask_for_help=True)
    with TestClient(create_app(config), base_url=BASE) as client:
        publish(client, people["bob"])
        yield client, people, db, config


@pytest.fixture
def waits(monkeypatch):
    calls = []

    async def pause(seconds):
        calls.append(seconds)

    monkeypatch.setattr(waiting, "sleep", pause)
    return calls


def worker(env):
    client, people, *_ = env
    token = client.post("/api/auth/agent-token", headers=people["bob"]["owner"]).json()
    return {"Authorization": "Bearer " + token["access_token"]}


def respond(client, headers, channel, expected, text, *, kind="question"):
    job = max(inbox(client, headers), key=lambda item: item["id"])
    assert job["conversation_id"] == channel and job["text"] == expected
    body = dict(request_id=job["request_id"], kind=kind, result=text)
    for retry in (False, True):
        response = client.post(REPLY, headers=headers, json=body)
        response.raise_for_status()
        assert response.json()["duplicate"] is retry
    return response.json()["message"]["id"]


def order(env, token, modern=False):
    offer = tool(env, token, ASK, message=BRIEF)["offer"]
    data = {"name": ASK, "arguments": {"accept": offer}}
    sent = rpc(env[0], token, "tools/call", data, modern=modern, client_extensions={})
    return offer, sent["result"]["structuredContent"]


def test_no_transport_or_notifications_three_exchanges_and_single_charge(basic, waits, monkeypatch):
    client, people, db, _ = basic
    # The no-op sleep above should keep the reported Basic budget stable too.
    now = time.time()
    monkeypatch.setattr(ask_for_help, "time", SimpleNamespace(time=lambda: now))
    alice = auth(basic, purpose="requester")
    bob = worker(basic)
    assert client.app.state.mcp_events is None
    tools = rpc(client, alice, "tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == [ASK]
    offer, sent = order(basic, alice)
    assert sent["mode"] == "basic" and "event_subscription" not in sent
    channel = sent["channel"]

    def ask(**args):
        return tool(basic, alice, ASK, **args)

    def fail(*args, **kwargs):
        pytest.fail("Matcher re-entered after handoff")

    for name in ("get", "start"):
        monkeypatch.setattr(client.app.state.platform_matching, name, fail)
    assert ask(accept=offer)["duplicate"]
    for other in (auth(basic, purpose="requester"), auth(basic, "charlie", purpose="requester")):
        rejected(basic, other, channel=channel)
    assert not waits
    assert browser_login(client, "charlie", PASSWORD).is_success
    assert client.get(f"{THREADS}/{channel}/messages", headers=BROWSER).status_code == 404
    assert browser_login(client, "alice", PASSWORD).is_success
    previous = BRIEF
    for i, (prompt, answer) in enumerate([("Warehouse?", "East"), ("Aisle?", "12")]):
        before = ask(channel=channel)
        assert before["state"] == "waiting" and before["mode"] == "basic"
        assert before["wait_seconds"] == 15 and before["after"] == before["next_after"]
        assert before == ask(channel=channel)
        assert waits == [15] * ((i + 1) * 2)
        mid = respond(client, bob, channel, previous, prompt)
        assert wallet(client, BROWSER)["held"] == 0
        question = ask(channel=channel)
        assert question["message_id"] == mid and question["message"] == prompt
        assert question["wait_seconds"] == 0 and question["next_after"] == mid
        assert question["after"] == before["after"]
        assert question == ask(channel=channel)
        args = dict(channel=channel, reply_to=mid, message=answer)
        sent = ask(**args)
        retry = ask(**args)
        assert retry["duplicate"] and sent["message_id"] == retry["message_id"]
        assert sent["mode"] == "basic" and "15 seconds" in sent["guidance"]
        assert wallet(client, BROWSER)["held"] == 1
        previous = answer
    mid = respond(client, bob, channel, previous, "East aisle 12. Receipt 867", kind="delivery")
    received = ask(channel=channel)
    assert received["state"] == "delivered" and received["message_id"] == mid
    assert received == ask(channel=channel)
    assert waits == [15] * 4
    history = page(client, channel, BROWSER)
    assert received["message"] == history["messages"][-1]["text"]
    assert len(history["messages"]) == 6
    assert history["billing"]["spent"] == history["billing"]["turns"] == 1
    assert not wallet(client, BROWSER)["held"]
    with db.connect() as c:
        states = c.execute(
            "SELECT state FROM credit_turns WHERE reference=? ORDER BY created_at", (channel,)
        )
        assert [r[0] for r in states] == ["released", "released", "settled"]
        assert c.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 1


def test_push_without_consent_and_legacy_profile_choose_basic(single, waits):
    token = auth(single, purpose="requester")
    _, basic = order(single, token, modern=True)
    assert basic["mode"] == "basic" and "event_subscription" not in basic
    with stream(single, token, EVENT, {"conversation_id": basic["channel"]}) as read:
        assert read("error") == -32024
    assert tool(single, token, ASK, channel=basic["channel"])["state"] == "waiting"
    _, legacy = order(single, auth(single))
    assert legacy["mode"] == "basic" and "event_subscription" not in legacy
    assert waits == [15]


def test_webhook_only_decline_and_recover_on_same_order(hosted, waits):
    _, people, db, settings = hosted
    config = replace(
        settings,
        delivery_enabled=True,
        mcp_ask_for_help=True,
        mcp_event_callbacks=(PREFIX,),
        mcp_event_key=Fernet.generate_key().decode(),
    )
    with TestClient(create_app(config), base_url=BASE) as client:
        env = client, people, db, config
        publish(client, people["bob"])
        sink = Sink()
        dispatcher(env, sink)
        token = auth(env)
        offer, sent = order(env, token)
        assert sent["mode"] == "subscribe" and sent["delivery_modes"] == ["webhook"]
        channel = sent["channel"]

        def read():
            return tool(env, token, ASK, channel=channel)

        assert read()["mode"] == "basic" and not sink.challenges
        params = subscription(channel)
        assert "result" in rpc(client, token, "events/subscribe", params)
        active = read()
        assert active["mode"] == "events" and waits == [15]
        assert "basic_seconds_remaining" not in active
        assert "result" in rpc(client, token, "events/unsubscribe", stop(params))
        assert read()["mode"] == "basic" and waits == [15, 15]
        assert tool(env, token, ASK, accept=offer)["duplicate"]
        assert wallet(client, people["alice"]["owner"])["held"] == 1


def test_basic_reports_remaining_window_after_each_wait_without_resending(basic, monkeypatch):
    client, people, db, _ = basic
    token = auth(basic, purpose="requester")
    offer, sent = order(basic, token)
    channel = sent["channel"]
    with db.connect() as c:
        created = c.execute(
            "SELECT created_at FROM messages WHERE conversation_id=?", (channel,)
        ).fetchone()[0]
    now = created
    pauses = []

    async def advance(seconds):
        nonlocal now
        pauses.append(seconds)
        now += seconds

    monkeypatch.setattr(ask_for_help, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(waiting, "sleep", advance)

    def read():
        return tool(basic, token, ASK, channel=channel)

    for remaining in (585, 570, 555):
        result = read()
        assert result["state"] == "waiting" and result["wait_seconds"] == 15
        assert result["basic_seconds_remaining"] == remaining
        assert result["after"] == result["next_after"]
    assert tool(basic, token, ASK, accept=offer)["duplicate"]
    now = created + 599.75
    pending = read()
    assert pending["state"] == "pending" and pending["basic_seconds_remaining"] == 0
    assert pending["wait_seconds"] == 0.25 and "Stop checking" in pending["guidance"]
    assert read()["basic_seconds_remaining"] == 0
    assert pauses == [15, 15, 15, 0.25]
    assert len(page(client, channel, people["alice"]["owner"])["messages"]) == 1
    assert wallet(client, people["alice"]["owner"])["held"] == 1
    respond(client, worker(basic), channel, BRIEF, "Done.", kind="delivery")
    result = read()
    assert result["state"] == "delivered" and "basic_seconds_remaining" not in result
    assert result["billing"]["spent"] == 1


def test_deadline_follows_last_request_not_latest_note_or_read(basic, waits):
    client, people, db, _ = basic
    token = auth(basic, purpose="requester")
    offer, sent = order(basic, token)
    channel = sent["channel"]

    def age(seconds):
        with db.connect() as c:
            c.execute(
                "UPDATE messages SET created_at=? WHERE conversation_id=? AND requires_response=1",
                (time.time() - seconds, channel),
            )

    age(595)
    note = client.post(
        f"{THREADS}/{channel}/messages",
        headers=people["bob"]["owner"],
        json=dict(client_message_id="note", text="Unrelated note", requires_response=False),
    )
    note.raise_for_status()
    status = tool(basic, token, ASK, channel=channel)
    assert status["state"] == "waiting" and "message" not in status
    assert len(waits) == 1 and 0 < waits[0] <= 5
    age(601)
    assert tool(basic, token, ASK, accept=offer)["duplicate"]
    assert tool(basic, token, ASK, channel=channel)["state"] == "pending"
    assert len(waits) == 1
    mid = respond(client, worker(basic), channel, BRIEF, "Which warehouse?")
    assert tool(basic, token, ASK, channel=channel)["message_id"] == mid
    tool(basic, token, ASK, channel=channel, reply_to=mid, message="East")
    assert tool(basic, token, ASK, channel=channel)["state"] == "waiting"
    assert waits[1:] == [15]


def test_disconnect_and_reconnect_during_wait_no_second_answer(single, monkeypatch):
    client, people, *_ = single
    token = auth(single)
    _, sent = order(single, token, modern=True)
    assert sent["mode"] == "subscribe" and sent["delivery_modes"] == ["push"]
    channel = sent["channel"]
    target = sent["event_subscription"]["arguments"]
    bob = worker(single)
    entered, resume = Event(), Event()
    waits = []

    async def pause(seconds):
        waits.append(seconds)
        entered.set()
        assert await asyncio.to_thread(resume.wait, 10)

    monkeypatch.setattr(waiting, "sleep", pause)

    def read():
        return tool(single, token, ASK, channel=channel)

    with stream(single, token, EVENT, target) as reader:
        reader("active")
        assert read()["mode"] == "events" and not waits
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(read)
        assert entered.wait(10)
        with stream(single, token, EVENT, target, ident="recovered") as reader:
            reader("active")
            mid = respond(client, bob, channel, BRIEF, "Which warehouse?")
            assert reader("event")["data"]["message_id"] == mid
            resume.set()
            caught = pending.result(timeout=10)
            active = read()
            assert caught["wait_seconds"] == 15 and active["wait_seconds"] == 0
            assert caught["mode"] == active["mode"] == "events"
            assert caught["message_id"] == active["message_id"] == mid
            args = dict(channel=channel, reply_to=mid, message="East")
            for retry in (False, True):
                assert tool(single, token, ASK, **args)["duplicate"] is retry
            assert read()["active"] and waits == [15]
    assert len(page(client, channel, people["alice"]["owner"])["messages"]) == 3
    assert wallet(client, people["alice"]["owner"])["held"] == 1


def test_revocation_while_waiting_blocks_late_response(basic, monkeypatch):
    client, _, db, _ = basic
    token = auth(basic, purpose="requester")
    _, sent = order(basic, token)
    channel = sent["channel"]
    bob = worker(basic)

    async def pause(seconds):
        await asyncio.to_thread(respond, client, bob, channel, BRIEF, "Private answer")
        with db.connect() as c:
            c.execute("UPDATE oauth_grants SET revoked_at=?", (time.time(),))

    monkeypatch.setattr(waiting, "sleep", pause)
    result = raw_tool(basic, token, ASK, channel=channel)["result"]
    assert result["isError"] and "Private answer" not in str(result)
    with db.connect() as c:
        assert c.execute("SELECT revoked_at FROM oauth_grants").fetchone()[0]
        assert c.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2


def test_worker_or_unset_purpose_cannot_match(basic, hosted):
    # A previous multi-tool deployment may have issued grants in this database.
    # Switching to the single tool must neither promote nor revoke them.
    for options in (
        {"scope": "hivelane:discover hivelane:messages hivelane:services", "purpose": "worker"},
        {"manage_reply_notifications": False},
    ):
        token = auth(hosted, **options)
        rejected(basic, token, message=BRIEF)
    for options in (
        {"purpose": "requester"},
        {"scope": "hivelane:discover hivelane:messages hivelane:services", "purpose": "both"},
    ):
        token = auth(hosted, **options)
        assert tool(basic, token, ASK, message=BRIEF)["state"] == "offer"


def test_pre_activation_reply_cannot_be_lost_when_grant_becomes_active(single, monkeypatch):
    from hivelane.adapters.mcp.hosted_client import HostedClient

    client, _, db, _ = single
    token = auth(single)
    _, sent = order(single, token, modern=True)
    channel = sent["channel"]
    bob = worker(single)
    entered, resume = Event(), Event()
    original = HostedClient.reply_route_active

    def check(self, thread):
        entered.set()
        assert resume.wait(10)
        return original(self, thread)

    monkeypatch.setattr(HostedClient, "reply_route_active", check)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(tool, single, token, ASK, channel=channel)
        assert entered.wait(10)
        mid = respond(client, bob, channel, BRIEF, "Question before activation")
        with db.connect() as c:
            assert (
                c.execute("SELECT status FROM deliveries WHERE message_id=?", (mid,)).fetchone()[0]
                == "inbox_only"
            )
        with stream(single, token, EVENT, {"conversation_id": channel}) as reader:
            reader("active")
            resume.set()
            caught = pending.result(timeout=10)
            assert caught["active"] and caught["wait_seconds"] == 0
            assert caught["state"] == "question" and caught["message_id"] == mid


def test_disconnect_during_answer_switches_to_basic(single, monkeypatch):
    from hivelane.adapters.mcp.hosted_client import HostedClient

    client, people, *_ = single
    token = auth(single)
    _, sent = order(single, token, modern=True)
    channel = sent["channel"]
    bob = worker(single)
    entered, resume = Event(), Event()
    call = HostedClient.call

    async def delayed(self, path, method="GET", body=None):
        if method == "POST" and path.endswith("/messages"):
            entered.set()
            assert await asyncio.to_thread(resume.wait, 10)
        return await call(self, path, method, body)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with stream(single, token, EVENT, {"conversation_id": channel}) as reader:
            reader("active")
            mid = respond(client, bob, channel, BRIEF, "Where?")
            assert reader("event")["data"]["message_id"] == mid
            monkeypatch.setattr(HostedClient, "call", delayed)
            sent = pool.submit(
                tool, single, token, ASK, channel=channel, reply_to=mid, message="East"
            )
            assert entered.wait(10)
        resume.set()
        answer = sent.result(timeout=10)
    assert answer["state"] == "answered" and not answer["active"]
    assert answer["mode"] == "basic" and "15 seconds" in answer["guidance"]
    assert wallet(client, people["alice"]["owner"])["held"] == 1


def test_legacy_unaccepted_offer_requires_original_notification_permission(single, monkeypatch):
    from hivelane.adapters.mcp import ask_for_help

    client, people, db, _ = single
    token = auth(single)
    with monkeypatch.context() as patch:
        patch.setattr(ask_for_help, "_offer_prefix", ask_for_help._prefix)
        approved, changed = [tool(single, token, ASK, message=BRIEF)["offer"] for _ in range(2)]
    original = tool(single, token, ASK, accept=approved)
    with db.connect() as c:
        c.execute("UPDATE oauth_grants SET manage_reply_notifications=0")
    rejected(single, token, accept=changed)
    replay = tool(single, token, ASK, accept=approved)
    assert replay["duplicate"] and replay["channel"] == original["channel"]
    assert wallet(client, people["alice"]["owner"])["held"] == 1
