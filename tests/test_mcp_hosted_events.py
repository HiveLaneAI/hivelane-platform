"""Signed Skill callbacks remain bound to the initial, identified OAuth requester."""

import base64
import hmac
import json
import ssl
from dataclasses import replace
from threading import Event

import pytest
import test_mcp_http
from cryptography.fernet import Fernet
from events_https import loopback_https
from test_hosted import ROOT, act, until, workspace
from test_hosted_budgets import cap, follow
from test_mcp_events import PREFIX, Sink, dispatcher, rpc, subscription
from test_mcp_hosted_orders import buyers as buyers
from test_mcp_hosted_orders import decide

from hivelane.delivery import DeliveryWorker

NAME = "hosted_task.updated"
initial = test_mcp_http.hosted


@pytest.fixture
def hosted(initial, monkeypatch, request):
    client, people, db, settings = initial

    async def idle(self, stopped):
        await stopped.wait()

    mode = getattr(request, "param", "manual")
    if mode == "disabled":
        return initial
    if mode == "push":
        return client, people, db, replace(settings, delivery_enabled=True, mcp_event_stream=True)
    if mode == "manual":
        monkeypatch.setattr(DeliveryWorker, "run", idle)
    settings = replace(
        settings,
        delivery_enabled=True,
        mcp_event_callbacks=(PREFIX,),
        mcp_event_key=Fernet.generate_key().decode(),
    )
    return client, people, db, settings


def connect_agent(buyers):
    *_, call, connect, _ = buyers
    token = connect(purpose="requester", manage_reply_notifications=True)
    call(token, "identity")
    return token


def start(buyers):
    owner, _, _, _, brief, call, *_ = buyers
    token = connect_agent(buyers)
    draft = call(token, "prepare_hosted_request", **brief)
    params = subscription(draft["request_id"])
    params.update(name=NAME, arguments={"request_id": draft["request_id"]})
    return token, draft, params


def dispatch(buyers, sink=None):
    return dispatcher((buyers[0], None, buyers[-1], None), sink)


def stop(params):
    return dict(
        name=NAME, arguments=params["arguments"], delivery={"url": params["delivery"]["url"]}
    )


@pytest.mark.parametrize("hosted", ["disabled"], indirect=True)
def test_hosted_events_disabled_by_default(buyers):
    owner = buyers[0]
    token, draft, _ = start(buyers)
    assert "events" not in draft
    assert "error" in rpc(owner, token, "events/list")
    assert decide(owner, draft).json()["status"] == "approved"


def test_hosted_event_consent_and_task_boundaries(buyers):
    owner, seller, _, plain, brief, call, connect, _ = buyers
    sink = Sink()
    worker = dispatch(buyers, sink)
    token, draft, sub = start(buyers)
    descriptors = rpc(owner, token, "events/list")["result"]["events"]
    assert [event["name"] for event in descriptors] == ["message.created", NAME]
    assert draft["events"]["arguments"] == sub["arguments"]
    for text in (descriptors[1]["description"], draft["events"]["instructions"]):
        assert "wait_seconds=0" in text and "wait_seconds=15" not in text
    assert draft["events"]["name"] == NAME
    assert "events" not in call(plain, "prepare_hosted_request", **brief)
    other = connect_agent(buyers)
    stranger = connect("charlie", purpose="requester", manage_reply_notifications=True)
    call(stranger, "identity")
    for denied in [other, plain, stranger]:
        assert rpc(owner, denied, "events/subscribe", sub)["error"]["code"] == -32024
    assert not sink.challenges
    key = rpc(owner, token, "events/subscribe", sub)["result"]["id"]
    assert rpc(owner, token, "events/subscribe", sub)["result"]["id"] == key
    state = call(token, "hosted_request_status", request_id=draft["request_id"])
    assert state["events"]["active"] is True
    assert "refreshBefore" in state["events"]["instructions"]
    assert not worker.run_once()
    job = decide(owner, draft).json()["task_id"]
    alias = {**sub, "arguments": {"task_id": job}}
    assert rpc(owner, other, "events/subscribe", alias)["error"]["code"] == -32024
    assert rpc(owner, token, "events/subscribe", alias)["result"]["id"] == key
    assert call(token, "reply_notification_status")["active_task_subscriptions"] == 1
    assert call(other, "reply_notification_status")["active_task_subscriptions"] == 0
    assert len(sink.challenges) == 1
    second = {**alias, "delivery": {**sub["delivery"], "url": PREFIX + "other"}}
    assert rpc(owner, token, "events/subscribe", second)["error"]["code"] == -32025
    assert worker.run_once()
    assert sink.events[0][2]["data"] == {
        "request_id": draft["request_id"],
        "task_id": job,
        "version": 1,
    }
    assert not worker.run_once()
    act(seller, job, "approve").raise_for_status()
    until(owner, job, "needs_input")
    assert rpc(owner, token, "events/unsubscribe", stop(alias))["result"] == {}
    assert not worker.run_once()
    assert len(sink.events) == 1
    act(owner, job, "cancel").raise_for_status()
    assert rpc(owner, token, "events/subscribe", sub)["error"]["code"] == -32024


@pytest.mark.parametrize("hosted", ["background"], indirect=True)
def test_signed_hosted_budget_roundtrip_without_polling(buyers, tmp_path, monkeypatch):
    owner, seller, _, _, _, call, *_ = buyers
    token, draft, sub = start(buyers)
    arrived = Event()
    updates = []
    key = base64.b64decode(sub["delivery"]["secret"][6:])

    def receive(url, headers, body):
        assert url == sub["delivery"]["url"]
        msg = headers["webhook-id"]
        signed = f"{msg}.{headers['webhook-timestamp']}.".encode() + body
        assert (
            headers["webhook-signature"]
            == "v1," + base64.b64encode(hmac.digest(key, signed, "sha256")).decode()
        )
        event = json.loads(body)
        if event.get("type") == "verification":
            return 200, json.dumps({"challenge": event["challenge"]}).encode()
        assert headers["X-MCP-Subscription-Id"] == sub_id
        assert event["name"] == NAME and msg.startswith("msg_")
        assert set(event) == {"eventId", "name", "data", "cursor", "timestamp"}
        assert set(event["data"]) == {"request_id", "task_id", "version"}
        updates.append(event)
        arrived.set()
        return 204, b""

    def read():
        assert arrived.wait(6)
        arrived.clear()
        data = updates[-1]["data"]
        assert (data["request_id"], data["task_id"]) == (draft["request_id"], job)
        task = call(token, "hosted_task", task_id=job)
        assert task == owner.get(ROOT + "/tasks/" + job).json()
        assert task["version"] == data["version"]
        return task

    with loopback_https(tmp_path, monkeypatch, receive):
        sub_id = rpc(owner, token, "events/subscribe", sub, modern=True)["result"]["id"]
        decision = owner.post(
            ROOT + "/requests/" + draft["request_id"], json=dict(action="approve", budget=cap())
        )
        job = decision.json()["task_id"]
        assert read()["status"] == "requested"
        act(seller, job, "approve").raise_for_status()
        for status, key_name in [("needs_input", "answer"), ("delivered", "revision")]:
            t = read()
            assert t["status"] == status
            params = follow(t, key_name)
            first = call(token, "prepare_hosted_message", **params)
            assert first["status"] == "approved" and "confirmation_url" not in first
            assert (
                call(token, "prepare_hosted_message", **params)["request_id"] == first["request_id"]
            )
        finished = read()
        assert finished["status"] == "delivered" and len(finished["messages"]) == 6
        assert len(updates) == len({e["eventId"] for e in updates}) == 4
        call(
            token,
            "hosted_task_action",
            action="accept",
            task_id=job,
            version=finished["version"],
            client_key="done",
        )
        assert workspace(owner)["wallet"]["available"] == 98
        reward = owner.get("/api/v1/credits/policy").json()["skill_reward"]
        assert workspace(seller)["wallet"]["available"] == 100 + 2 * reward
        assert rpc(owner, token, "events/subscribe", sub)["error"]["code"] == -32024


@pytest.mark.parametrize(
    ("timing", "failure"), [("during", "http"), ("late", "http"), ("late", "tls")]
)
def test_racing_approval_catches_up_and_retries_same_version(buyers, timing, failure):
    owner, seller, *_, db = buyers
    token, draft, sub = start(buyers)
    sink = Sink()

    def approve():
        job = decide(owner, draft).json()["task_id"]
        act(seller, job, "approve").raise_for_status()
        return until(owner, job, "needs_input")

    def callback(url, headers, body):
        if json.loads(body).get("type") == "verification" and timing == "during":
            approve()
        response = sink(url, headers, body)
        if failure == "tls" and len(sink.events) == 1:
            raise ssl.SSLEOFError("simulated TLS disconnect")
        return response

    worker = dispatch(buyers, callback)
    if timing == "late":
        task = approve()
        sub["arguments"] = {"task_id": task["id"]}
    assert "result" in rpc(owner, token, "events/subscribe", sub, modern=True)
    if failure == "http":
        sink.status = 503
    assert worker.run_once()
    first = sink.events[-1]
    assert first[2]["data"]["version"] == 3
    assert not worker.run_once()
    with db.connect() as c:
        attempts, lease, retry = c.execute(
            "SELECT attempts,lease_token,next_attempt_at FROM mcp_hosted_routes"
        ).fetchone()
        assert attempts == 1 and lease is None and retry is not None
        c.execute("UPDATE mcp_hosted_routes SET next_attempt_at=0")
    sink.status = 204
    assert worker.run_once()
    second = sink.events[-1]
    assert first[2] == second[2]
    assert first[1]["webhook-id"] == second[1]["webhook-id"]
    assert "result" in rpc(owner, token, "events/subscribe", sub, modern=True)
    assert not worker.run_once()
    assert len(sink.events) == 2
    assert workspace(owner)["wallet"]["available"] == 100


@pytest.mark.parametrize("case", ["unsubscribe", "revoke", "expire", "close", "role"])
def test_hosted_event_revocation_wins_over_claim(buyers, case):
    owner, *_, db = buyers
    token, draft, sub = start(buyers)
    sink = Sink()
    worker = dispatch(buyers, sink)
    assert "result" in rpc(owner, token, "events/subscribe", sub)
    job = decide(owner, draft).json()["task_id"]
    event = worker.claim()
    assert event and event["hosted"]
    if case == "unsubscribe":
        assert rpc(owner, token, "events/unsubscribe", stop(sub))["result"] == {}
    elif case == "revoke":
        owner.app.state.oauth.revoke_token(token)
    elif case == "close":
        act(owner, job, "cancel").raise_for_status()
    else:
        with db.connect() as c:
            if case == "expire":
                c.execute("UPDATE mcp_hosted_routes SET expires_at=1")
            else:
                c.execute("UPDATE oauth_grants SET setup_purpose='worker'")
    assert worker.events.send_hosted(event) == 410
    # The worker may encounter an expired lease between its periodic cleanups.
    assert not worker.run_once()
    with db.connect() as c:
        assert (
            c.execute(
                "SELECT outcome FROM hosted_attempts WHERE id=?", (event["lease_token"],)
            ).fetchone()[0]
            == "expired"
        )
    worker.next_cleanup = 0
    assert not worker.run_once() and not sink.events
    with db.connect() as c:
        assert not c.execute(
            "SELECT 1 FROM mcp_hosted_routes WHERE sealed_target IS NOT NULL"
        ).fetchone()


def test_unsubscribe_while_hosted_receiver_is_verifying(buyers):
    owner, *_, db = buyers
    token, draft, sub = start(buyers)

    def abandon(url, headers, body):
        assert rpc(owner, token, "events/unsubscribe", stop(sub))["result"] == {}
        return 200, json.dumps({"challenge": json.loads(body)["challenge"]}).encode()

    worker = dispatch(buyers, abandon)
    assert rpc(owner, token, "events/subscribe", sub)["error"]["code"] == -32024
    decide(owner, draft).raise_for_status()
    assert not worker.run_once()
    with db.connect() as c:
        assert not c.execute(
            "SELECT 1 FROM mcp_hosted_routes WHERE sealed_target IS NOT NULL"
        ).fetchone()


def test_new_reply_supersedes_attempt_and_web_reapproval_keeps_route(buyers):
    owner, seller, _, _, _, call, _, db = buyers
    token, draft, sub = start(buyers)
    sink = Sink()
    worker = dispatch(buyers, sink)
    assert "result" in rpc(owner, token, "events/subscribe", sub)
    path = ROOT + "/requests/"
    job = owner.post(path + draft["request_id"], json=dict(action="approve", budget=cap(1))).json()[
        "task_id"
    ]
    stale = worker.claim()
    assert stale["version"] == 1
    act(seller, job, "approve").raise_for_status()
    first = until(owner, job, "needs_input")
    assert worker.events.send_hosted(stale) == 410
    assert worker.run_once() and sink.events[-1][2]["data"]["version"] == first["version"]
    with db.connect() as c:
        outcome = c.execute(
            "SELECT outcome FROM hosted_attempts WHERE id=?", (stale["lease_token"],)
        ).fetchone()
        assert outcome[0] == "superseded"
    answer = call(token, "prepare_hosted_message", **follow(first, "answer"))
    assert answer["status"] == "approved"
    delivered = until(owner, job, "delivered")
    assert worker.run_once()
    pending = call(token, "prepare_hosted_message", **follow(delivered, "revision"))
    assert pending["status"] == "pending" and pending["events"]["arguments"] == sub["arguments"]
    assert "Subscribe once" not in pending["events"]["instructions"]
    assert "final" in pending["events"]["instructions"]
    assert "My tasks" in draft["next_step"]
    assert "Subscribe once" in draft["events"]["instructions"]
    assert "Do not poll while subscribed" in draft["events"]["instructions"]
    assert "use Basic on the same order" in draft["events"]["instructions"]
    assert "final" in draft["events"]["instructions"]
    assert not worker.run_once()
    owner.post(
        path + pending["request_id"], json=dict(action="approve", budget=cap(2, 1))
    ).raise_for_status()
    final = until(owner, job, "delivered")
    assert final["budget"]["spent"] == 2
    assert worker.run_once()
    assert [e[2]["data"]["version"] for e in sink.events] == [3, 5, 7]
    assert all(e[2]["data"]["request_id"] == draft["request_id"] for e in sink.events)
    assert not worker.run_once()


@pytest.mark.parametrize("outcome", ["failed", "declined", "unsubscribe", "revoke"])
def test_hosted_terminal_notice_replaces_unread_approval(buyers, monkeypatch, outcome):
    from hivelane.modules.hosted import runner

    owner, seller, _, _, _, call, _, db = buyers
    token, draft, sub = start(buyers)
    sink = Sink()
    worker = dispatch(buyers, sink)
    assert "result" in rpc(owner, token, "events/subscribe", sub)
    job = decide(owner, draft).json()["task_id"]
    if outcome == "failed":
        monkeypatch.setattr(runner, "generate", lambda *args: ("error", ""))
        act(seller, job, "approve").raise_for_status()
        task = until(owner, job, "failed")
    else:
        act(seller, job, "decline").raise_for_status()
        task = until(owner, job, "declined")
    assert workspace(owner)["wallet"]["available"] == 100
    assert rpc(owner, token, "events/subscribe", sub)["error"]["code"] == -32024
    if outcome == "unsubscribe":
        assert "result" in rpc(owner, token, "events/unsubscribe", stop(sub))
    elif outcome == "revoke":
        owner.app.state.oauth.revoke_token(token)
    else:
        assert worker.run_once()
        assert sink.events[0][2]["data"] == {
            "request_id": draft["request_id"],
            "task_id": job,
            "version": task["version"],
        }
        assert call(token, "hosted_task", task_id=job)["status"] == outcome
    assert not worker.run_once()
    assert len(sink.events) == int(outcome in ("failed", "declined"))
    with db.connect() as c:
        assert not c.execute(
            "SELECT 1 FROM mcp_hosted_routes WHERE sealed_target IS NOT NULL"
        ).fetchone()


@pytest.mark.parametrize("code,count", [(204, 1), (410, 1), (413, 1), (503, 3)])
def test_hosted_attempt_receipts_survive_restart_without_replaying(buyers, code, count):
    owner, *_, db = buyers
    token, draft, sub = start(buyers)
    sink = Sink()
    dispatch(buyers, sink)
    assert "result" in rpc(owner, token, "events/subscribe", sub)
    job = decide(owner, draft).json()["task_id"]
    sink.status = code
    for n in range(count):
        worker = dispatch(buyers, sink)
        assert worker.run_once()
        assert not worker.run_once()
        with db.connect() as c:
            receipt = c.execute(
                "SELECT * FROM hosted_attempts WHERE attempt=?", (n + 1,)
            ).fetchone()
            assert receipt["task_id"] == job and receipt["version"] == 1
            assert receipt["http_status"] == code and receipt["finished_at"]
            assert receipt["outcome"] == (
                "accepted" if code == 204 else "retry" if n + 1 < count else "failed"
            )
            assert "https:" not in str(tuple(receipt)) and "secret" not in str(tuple(receipt))
            if n + 1 < count:
                c.execute("UPDATE mcp_hosted_routes SET next_attempt_at=0")
    assert len(sink.events) == count and workspace(owner)["wallet"]["held"] == 1
    assert buyers[5](token, "hosted_task", task_id=job)["status"] == "requested"


@pytest.mark.parametrize(
    ("stage", "stop_by", "outcome"),
    [
        ("queued", "advance", "superseded"),
        ("retry", "advance", "superseded"),
        ("in_flight", "advance", "superseded"),
        ("accepted", "advance", "accepted"),
        ("queued", "revoke", "expired"),
        ("retry", "revoke", "expired"),
        ("in_flight", "revoke", "expired"),
        ("accepted", "revoke", "accepted"),
        ("queued", "unsubscribe", "expired"),
        ("retry", "expire", "expired"),
    ],
)
def test_retiring_queued_version_closes_one_receipt(buyers, stage, stop_by, outcome):
    from hivelane.modules.hosted import events

    owner, seller, *_, db = buyers
    token, draft, sub = start(buyers)
    sink = Sink()
    worker = dispatch(buyers, sink)
    assert "result" in rpc(owner, token, "events/subscribe", sub)
    job = decide(owner, draft).json()["task_id"]
    if stage == "in_flight":
        original = worker.claim()
        assert original["version"] == 1
    elif stage in ("accepted", "retry"):
        sink.status = 204 if stage == "accepted" else 503
        assert worker.run_once()
        # An idempotent renewal must leave the current queue or receipt intact.
        assert "result" in rpc(owner, token, "events/subscribe", sub)

    if stop_by == "advance":
        act(seller, job, "decline").raise_for_status()
    elif stop_by == "revoke":
        owner.app.state.oauth.revoke_token(token)
    elif stop_by == "unsubscribe":
        assert "result" in rpc(owner, token, "events/unsubscribe", stop(sub))
    else:
        with db.connect() as c:
            c.execute("UPDATE mcp_hosted_routes SET expires_at=1")
            events.purge(c, 2)

    def receipt():
        with db.connect() as c:
            (row,) = c.execute(
                "SELECT * FROM hosted_attempts WHERE task_id=? AND version=1", (job,)
            )
            return dict(row)

    saved = receipt()
    assert saved["outcome"] == outcome
    assert saved["attempt"] == (0 if stage == "queued" else 1)
    assert saved["finished_at"] >= saved["started_at"]
    assert saved["http_status"] == {"accepted": 204, "retry": 503}.get(stage)
    assert saved["request_id"] == draft["request_id"]
    assert saved["error"] == ("http_503" if stage == "retry" else None)
    for private in [sub["delivery"]["url"], sub["delivery"]["secret"], buyers[4]["body"]]:
        assert private not in str(saved)
    if stage == "in_flight":
        with db.connect() as c:
            events.finish(c, original, None, status="accepted", code=204, error=None)
    sink.status = 204
    restarted = dispatch(buyers, sink)
    assert restarted.run_once() == (stop_by == "advance")
    assert not restarted.run_once()
    assert saved == receipt()
    assert len(sink.events) == int(stage in ("accepted", "retry")) + int(stop_by == "advance")
    if stop_by == "advance":
        with db.connect() as c:
            assert [
                tuple(r)
                for r in c.execute(
                    "SELECT version,attempt,outcome FROM hosted_attempts WHERE version>1"
                )
            ] == [(2, 1, "accepted")]


def test_seller_closure_keeps_undelivered_final_version_receipt(buyers):
    owner, seller, *_, db = buyers
    token, draft, sub = start(buyers)
    worker = dispatch(buyers, Sink())
    assert "result" in rpc(owner, token, "events/subscribe", sub)
    job = decide(owner, draft).json()["task_id"]
    act(seller, job, "decline").raise_for_status()
    seller.post(
        "/api/account/delete",
        json=dict(username="bob", current_password=test_mcp_http.PASSWORD),
    ).raise_for_status()
    assert not worker.run_once()
    with db.connect() as c:
        assert [
            tuple(r)
            for r in c.execute(
                "SELECT version,attempt,outcome FROM hosted_attempts "
                "WHERE task_id=? ORDER BY version",
                (job,),
            )
        ] == [(1, 0, "superseded"), (2, 0, "expired")]


@pytest.mark.parametrize("hosted", ["push"], indirect=True)
def test_hosted_stream_bound_to_one_buyer_and_order(buyers):
    from test_mcp_stream import stream

    owner, seller, stranger, _, _, call, *_ = buyers
    client = owner.lifespan_client
    token, draft, sub = start(buyers)
    other = connect_agent(buyers)
    args = sub["arguments"]
    assert draft["events"]["arguments"] == args
    assert draft["events"]["active"] is False
    assert "Open events/stream" in draft["events"]["instructions"]
    desc = rpc(client, token, "events/list", modern=True)["result"]["events"]
    assert next(d for d in desc if d["name"] == NAME)["delivery"] == ["push"]
    with stream((client,), other, NAME, args) as wrong:
        assert wrong("error") == -32024
    with stream((client,), token, NAME, args) as read:
        assert not read("active")["truncated"]
        state = call(token, "hosted_request_status", **args)
        assert state["events"]["active"] is True
        assert "session open" in state["events"]["instructions"]
        assert "once with wait_seconds=0" in state["events"]["instructions"]
        job = owner.post(
            ROOT + "/requests/" + draft["request_id"], json=dict(action="approve", budget=cap())
        ).json()["task_id"]
        assert stranger.get(ROOT + "/tasks/" + job).status_code in (403, 404)
        with stream((client,), token, NAME, {"task_id": job}) as duplicate:
            assert duplicate("error") == -32025
        with stream((client,), other, NAME, {"task_id": job}) as wrong:
            assert wrong("error") == -32024
        seen = set()

        def update(status):
            frame = read("event")
            assert frame["name"] == NAME and frame["eventId"] not in seen
            seen.add(frame["eventId"])
            task = call(token, "hosted_task", task_id=job)
            assert task == owner.get(ROOT + "/tasks/" + job).json()
            assert task["status"] == status
            assert frame["data"] == dict(**args, task_id=job, version=task["version"])
            return task, frame["cursor"]

        update("requested")
        act(seller, job, "approve").raise_for_status()
        for status, key in [("needs_input", "answer"), ("delivered", "revision")]:
            task, _ = update(status)
            result = call(token, "prepare_hosted_message", **follow(task, key))
            assert result["status"] == "approved"
        final, cursor = update("delivered")
        assert len(final["messages"]) == 6 and len(seen) == 4
    assert call(token, "reply_notification_status")["active_task_subscriptions"] == 0
    state = call(token, "hosted_request_status", **args)
    assert state["task_id"] == job and state["events"]["active"] is False
    assert "No active subscription" in state["events"]["instructions"]
    assert "before presenting" not in state["events"]["instructions"]
    with stream(
        (client,), token, NAME, {"task_id": job}, cursor=cursor, heartbeatMs=1000
    ) as resumed:
        assert resumed("active")["truncated"]
        latest = resumed("event")
        assert latest["eventId"] in seen and latest["data"]["version"] == final["version"]
        act(owner, job, "accept").raise_for_status()
        assert resumed("terminated")["error"]["code"] == -32024
    with stream((client,), token, NAME, args) as closed:
        assert closed("error") == -32024
