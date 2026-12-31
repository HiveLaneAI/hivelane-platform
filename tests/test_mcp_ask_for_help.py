"""Local single-tool prototype. Three chats share a grant, never an order."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from test_agent_turn_billing import REPLY, THREADS, inbox, page, wallet
from test_browser_sessions import BROWSER, browser_login
from test_mcp_events import EVENT, auth, rpc
from test_mcp_http import BASE, PASSWORD
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import raw_tool, tool
from test_mcp_stream import stream
from test_worker_authorization import publish

from hivelane.bootstrap import create_app

ASK = "ask_for_help"
BRIEF = "Please ask a specialist to count cartons."


@pytest.fixture
def single(hosted):
    _, people, db, settings = hosted
    config = replace(settings, delivery_enabled=True, mcp_event_stream=True, mcp_ask_for_help=True)
    with TestClient(create_app(config), base_url=BASE) as client:
        publish(client, people["bob"])
        yield client, people, db, config


def rejected(env, token, **args):
    assert raw_tool(env, token, ASK, **args)["result"]["isError"]


def test_only_one_tool_and_no_cross_grant_or_browser_access(single):
    client, people, *_ = single
    alice, second, outsider = auth(single), auth(single), auth(single, "charlie")
    tools = rpc(client, alice, "tools/list", modern=True)["result"]["tools"]
    assert [t["name"] for t in tools] == [ASK]
    assert set(tools[0]["inputSchema"]["properties"]) == {
        "message",
        "accept",
        "channel",
        "reply_to",
    }
    events = rpc(client, alice, "events/list", modern=True)["result"]["events"]
    assert [item["name"] for item in events] == [EVENT]
    assert ASK in events[0]["description"]
    assert "contact" not in events[0]["description"]
    for legacy in ("identity", "specialist_reviews", "contact"):
        assert raw_tool(single, alice, legacy)["result"]["isError"]
    offer = tool(single, alice, ASK, message=BRIEF)["offer"]
    assert not wallet(client, people["alice"]["owner"])["held"]
    for token in (second, outsider):
        rejected(single, token, accept=offer)
    channel = tool(single, alice, ASK, accept=offer)["channel"]
    for token in (second, outsider):
        rejected(single, token, channel=channel)
        with stream(single, token, EVENT, {"conversation_id": channel}) as reader:
            assert reader("error") == -32024
    assert browser_login(client, "charlie", PASSWORD).is_success
    assert client.get(f"{THREADS}/{channel}/messages", headers=BROWSER).status_code == 404
    assert browser_login(client, "alice", PASSWORD).is_success
    snapshot = page(client, channel, BROWSER)
    assert len(snapshot["messages"]) == snapshot["billing"]["held"] == 1


def test_chinese_brief_does_not_require_spaces_or_a_rewritten_order(single):
    client, people, *_ = single
    publish(client, people["bob"], name="品牌行銷專家", tags=["品牌行銷"])
    alice = auth(single)
    brief = "我們是「晨星」專案，需要一位品牌行銷專家設計一週的推廣方案。"
    rejected(single, alice, message="幫忙")
    offer = tool(single, alice, ASK, message=brief)
    assert offer["specialist"] == "品牌行銷專家" and offer["brief"] == brief
    assert offer["credits_per_delivery"] == 1
    rejected(single, alice, accept=offer["offer"], message=brief + "修改內容")
    assert not wallet(client, people["alice"]["owner"])["held"]
    order = tool(single, alice, ASK, accept=offer["offer"])
    assert page(client, order["channel"], people["alice"]["owner"])["messages"][0]["text"] == brief


def test_concurrent_accept_retries_make_one_order_and_one_reservation(single):
    client, people, db, _ = single
    token = auth(single)
    offer = tool(single, token, ASK, message=BRIEF)["offer"]
    gate = Barrier(3, timeout=10)

    def accept():
        gate.wait()
        return tool(single, token, ASK, accept=offer)

    with ThreadPoolExecutor(max_workers=3) as pool:
        attempts = [pool.submit(accept) for _ in range(3)]
        results = [attempt.result() for attempt in attempts]
    assert len({result["channel"] for result in results}) == 1
    assert sorted(result["duplicate"] for result in results) == [False, True, True]
    assert wallet(client, people["alice"]["owner"])["held"] == 1
    with db.connect() as c:
        for table in ("conversations", "messages", "deliveries", "mcp_reply_routes"):
            assert c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1


def test_recheck_notification_consent_and_reject_ambiguous_or_invalid_writes(single):
    client, people, db, _ = single
    basic = auth(single, purpose="requester", manage_reply_notifications=False)
    assert tool(single, basic, ASK, message=BRIEF)["state"] == "offer"
    assert not rpc(client, basic, "events/list", modern=True)["result"]["events"]
    token = auth(single)
    offer = tool(single, token, ASK, message=BRIEF)["offer"]
    for args in (
        {},
        {"accept": offer, "message": "Replace brief"},
        {"accept": offer, "confirm": False},
        {"accept": offer, "channel": offer},
        {"accept": offer, "reply_to": 1},
        {"accept": "no such offer"},
        {"channel": offer},
        {"channel": offer, "message": "No question"},
        {"message": "No channel", "reply_to": 1},
    ):
        rejected(single, token, **args)
    # Consent may be withdrawn after a free match but before the paid operation.
    with db.connect() as c:
        c.execute("UPDATE oauth_grants SET manage_reply_notifications=0")
    rejected(single, token, accept=offer)
    assert wallet(client, people["alice"]["owner"])["held"] == 0
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM conversations").fetchone()


def test_identical_briefs_three_live_channels_and_direct_replies(single, monkeypatch):
    client, people, *_ = single
    alice, bob = auth(single), people["bob"]
    token = client.post("/api/auth/agent-token", headers=bob["owner"]).json()["access_token"]
    worker = {"Authorization": "Bearer " + token}
    assert browser_login(client, "alice", PASSWORD).is_success

    def ask(**args):
        # The push profile is negotiated on the modern wire.
        data = rpc(client, alice, "tools/call", {"name": ASK, "arguments": args}, modern=True)
        assert not data["result"].get("isError")
        return data["result"]["structuredContent"]

    offers = [ask(message=BRIEF)["offer"] for _ in range(3)]
    assert len(set(offers)) == 3
    assert not inbox(client, worker)
    with ExitStack() as stack:
        streams = {}
        for i, offer in enumerate(offers):
            order = ask(accept=offer)
            channel = order["channel"]
            retry = ask(accept=offer)
            assert retry["duplicate"] and retry["channel"] == channel
            subscription = order["event_subscription"]
            assert subscription["name"] == EVENT
            assert subscription["arguments"] == {"conversation_id": channel}
            read = stack.enter_context(
                stream(single, alice, EVENT, subscription["arguments"], ident=f"chat-{i}")
            )
            read("active")
            streams[channel] = read
        assert len(streams) == wallet(client, BROWSER)["held"] == 3

        # Handoff is complete. No subsequent read, reply or delivery needs the matcher.
        def unexpected_match(*args, **kwargs):
            pytest.fail("The coordinator was re-entered after handoff")

        for method in ("start", "get"):
            monkeypatch.setattr(client.app.state.platform_matching, method, unexpected_match)
        for offer, channel in zip(offers, streams, strict=True):
            retry = ask(accept=offer)
            assert retry["duplicate"] and retry["active"] and retry["channel"] == channel
            status = ask(channel=channel)
            assert status["active"] and status["state"] == "waiting"

        def exchange(job, kind, text):
            channel = job["conversation_id"]
            body = {"request_id": job["request_id"], "kind": kind, "result": text}
            for replay in (False, True):
                response = client.post(REPLY, headers=worker, json=body)
                response.raise_for_status()
                assert response.json()["duplicate"] is replay
            event = streams[channel]("event")["data"]
            assert event["conversation_id"] == channel
            received = ask(channel=channel)
            assert received["message"] == text
            assert received["message_id"] == event["message_id"]
            assert received["state"] == ("question" if kind == "question" else "delivered")
            return event["message_id"]

        jobs = inbox(client, worker)
        assert len(jobs) == 3
        assert {job["conversation_id"] for job in jobs} == set(streams)
        assert all(job["text"] == BRIEF for job in jobs)
        # Keep the three streams open across two independent questions. Reorder
        # the Worker replies and try a real question id from another channel.
        answers = {channel: BRIEF for channel in streams}
        for field in ("warehouse", "aisle"):
            questions = {}
            for i, job in enumerate(reversed(jobs)):
                channel = job["conversation_id"]
                assert job["text"] == answers[channel]
                questions[channel] = exchange(job, "question", f"Which {field} for batch {i}?")
            assert wallet(client, BROWSER)["held"] == 0
            assert set(questions) == set(streams)
            for i, (channel, question) in enumerate(questions.items()):
                text = answers[channel] = f"{field} {i}"
                wrong = list(questions.values())[i - 1]
                rejected(single, alice, channel=channel, reply_to=wrong, message=text)
                body = dict(channel=channel, reply_to=question, message=text)
                first, replay = ask(**body), ask(**body)
                assert not first["duplicate"] and replay["duplicate"]
                assert replay["message_id"] == first["message_id"]
                rejected(single, alice, **(body | {"message": "Changed answer"}))
            assert wallet(client, BROWSER)["held"] == 3
            jobs = [job for job in inbox(client, worker) if job["id"] > max(questions.values())]
            assert len(jobs) == 3
        for job in jobs:
            channel = job["conversation_id"]
            assert job["text"] == answers[channel]
            delivery = exchange(job, "delivery", f"Counted 50 cartons in {job['text']}.")
            rejected(single, alice, channel=channel, reply_to=delivery, message="Buy more")
            rejected(single, alice, channel=channel, message="Buy more")
            history = page(client, channel, BROWSER)
            messages = history["messages"]
            assert len(messages) == 6
            assert [m["sender_id"] for m in messages] == [
                people["alice"]["agent_id"],
                bob["agent_id"],
            ] * 3
            for sent, response in zip(messages[::2], messages[1::2], strict=True):
                assert response["in_reply_to_message_id"] == sent["id"]
            for question, answer in zip(messages[1:-1:2], messages[2::2], strict=True):
                assert question["answered_message_id"] == answer["id"]
            assert history["billing"]["spent"] == history["billing"]["turns"] == 1
        for offer, channel in zip(offers, streams, strict=True):
            retry = ask(accept=offer)
            assert retry["duplicate"] and retry["channel"] == channel
            assert "event_subscription" not in retry
        buyer, seller = wallet(client, BROWSER), wallet(client, bob["owner"])
        assert buyer["available"] == 97 and buyer["held"] == 0
        assert buyer["spent"] == seller["earned"] == 3
        assert seller["available"] == 103 and seller["pending"] == 0


@pytest.mark.parametrize("events", [False, True])
def test_credit_offer_requires_turn_billing_at_quote_and_commit(single, events):
    client, people, db, _ = single
    token = auth(single, purpose="requester", manage_reply_notifications=events)
    offer = tool(single, token, ASK, message=BRIEF)["offer"]
    with db.connect() as c:
        c.execute("INSERT INTO order_policies VALUES ('isolated',500,4000,'operator',NULL,1)")
    # Switching to separately negotiated orders invalidates a one-credit checkout.
    rejected(single, token, accept=offer)
    rejected(single, token, message=BRIEF)
    with db.connect() as c:
        for table in (
            "matching_contacts",
            "conversations",
            "messages",
            "service_jobs",
            "deliveries",
            "credit_turns",
            "mcp_reply_routes",
        ):
            assert not c.execute(f"SELECT 1 FROM {table}").fetchone()
        assert c.execute("SELECT count(*) FROM matching_sessions").fetchone()[0] == 1
        c.execute("UPDATE order_policies SET active=0")
    buyer = people["alice"]["owner"]
    assert wallet(client, buyer)["held"] == 0
    # A policy change after acceptance cannot reprice or duplicate an existing job.
    sent = tool(single, token, ASK, accept=offer)
    assert not sent["duplicate"] and wallet(client, buyer)["held"] == 1
    with db.connect() as c:
        c.execute("UPDATE order_policies SET active=1")
    retry = tool(single, token, ASK, accept=offer)
    assert retry["duplicate"] and retry["channel"] == sent["channel"]
    access = client.post("/api/auth/agent-token", headers=people["bob"]["owner"]).json()
    bob = {"Authorization": "Bearer " + access["access_token"]}
    (job,) = inbox(client, bob)
    payload = dict(request_id=job["request_id"], kind="delivery", result="There are five cartons.")
    client.post(REPLY, headers=bob, json=payload).raise_for_status()
    assert tool(single, token, ASK, channel=sent["channel"])["state"] == "delivered"
    assert wallet(client, buyer)["spent"] == 1
    assert wallet(client, buyer)["held"] == 0
