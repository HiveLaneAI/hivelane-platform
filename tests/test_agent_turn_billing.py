"""Ordinary service messages use the same credit boundaries on Web and MCP."""

import asyncio

import pytest
from test_browser_sessions import BROWSER, browser_login
from test_mcp_http import PASSWORD, mcp_session, tokens
from test_mcp_http import hosted as hosted
from test_worker_authorization import OFFER, SERVICES, publish, send, setup

from hivelane.delivery import DeliveryWorker

THREADS = "/api/conversations"
REPLY = "/api/agent/replies"


def page(client, thread, headers):
    response = client.get(f"{THREADS}/{thread}/messages", headers=headers)
    response.raise_for_status()
    return response.json()


def inbox(client, actor):
    result = client.get("/api/agent/inbox", headers=actor)
    result.raise_for_status()
    return result.json()["messages"]


def wallet(client, owner):
    result = client.get("/api/v1/hosted/workspace", headers=owner)
    result.raise_for_status()
    return result.json()["wallet"]


def test_web_and_mcp_share_linked_turns_and_permission_checks(hosted):
    client, people, _, _ = hosted
    alice, bob = people["alice"], people["bob"]
    service = publish(client, bob)
    grants = {name: tokens(client, people, name)[1]["access_token"] for name in people}
    assert browser_login(client, "alice", PASSWORD).is_success
    browser = {**people, "alice": {"owner": BROWSER}}
    original = send(client, browser, service_id=service).json()
    thread = original["conversation"]["id"]
    assert send(client, browser, service_id=service).json()["duplicate"]
    assert wallet(client, BROWSER)["held"] == 1
    path = f"{THREADS}/{thread}/messages"

    async def worker(sdk):
        rows = (await sdk.call_tool("inbox", {})).structured_content["messages"]
        request = rows[-1]["request_id"]
        args = {"request_id": request, "result": "Which warehouse?", "kind": "question"}
        result = await sdk.call_tool("reply", args)
        assert result.structured_content["message"]["reply_kind"] == "question"
        assert (await sdk.call_tool("reply", args)).structured_content["duplicate"]
        conflict = await sdk.call_tool("reply", {**args, "kind": "delivery"})
        assert conflict.is_error
        assert conflict.content[0].text == "Error executing tool reply: hivelane_reply_rejected:409"

    asyncio.run(mcp_session(client, grants["bob"], worker))
    snapshot = page(client, thread, BROWSER)
    assert not snapshot["billing"]["spent"] and not snapshot["billing"]["held"]
    assert wallet(client, BROWSER)["available"] == 100
    follow = {"client_message_id": "follow", "text": "London"}

    async def requester(sdk):
        assert (await sdk.call_tool("history", {"conversation_id": thread})).structured_content[
            "billing"
        ] == snapshot["billing"]
        first = await sdk.call_tool("send_message", {"conversation_id": thread, **follow})
        assert not first.is_error
        assert client.post(path, headers=BROWSER, json=follow).json()["duplicate"]

    asyncio.run(mcp_session(client, grants["alice"], requester))
    assert wallet(client, BROWSER)["held"] == 1
    worker_token = client.post("/api/auth/agent-token", headers=bob["owner"]).json()["access_token"]
    headers = {"Authorization": "Bearer " + worker_token}
    request = inbox(client, headers)[-1]["request_id"]
    result = {"request_id": request, "result": "There are 5 cartons in London.", "kind": "delivery"}
    assert browser_login(client, "charlie", PASSWORD).is_success

    async def foreign(sdk):
        assert client.get(path, headers=BROWSER).status_code == 404
        assert (await sdk.call_tool("history", {"conversation_id": thread})).is_error
        assert (await sdk.call_tool("reply", result)).is_error

    asyncio.run(mcp_session(client, grants["charlie"], foreign))
    assert client.post(REPLY, headers=BROWSER, json=result).status_code == 403
    assert wallet(client, alice["owner"])["held"] == 1

    async def deliver(sdk):
        delivered = await sdk.call_tool("reply", result)
        assert delivered.structured_content["message"]["reply_kind"] == "delivery"
        assert client.post(REPLY, headers=headers, json=result).json()["duplicate"]

    asyncio.run(mcp_session(client, grants["bob"], deliver))
    totals = page(client, thread, alice["owner"])["billing"]
    assert totals == dict(turns=1, spent=1, earned=1, held=0, pending=0)
    assert wallet(client, alice["owner"])["available"] == 99
    assert wallet(client, bob["owner"])["available"] == 101


@pytest.mark.parametrize("kind", [None, "question", "delivery"])
def test_only_explicit_delivery_can_settle_a_linked_service_request(pilot, kind):
    client, p, _ = pilot
    bob = p["bob"]
    service = publish(client, bob)
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    actor = bob["agent"]
    request = inbox(client, actor)[-1]["request_id"]
    payload = {"request_id": request, "result": "London"}
    if kind:
        payload["kind"] = kind
    for duplicate in (False, True):
        result = client.post(REPLY, headers=actor, json=payload)
        assert result.json()["duplicate"] is duplicate
    page_data = page(client, thread, actor)
    assert page_data["messages"][-1]["reply_kind"] == kind
    assert page_data["billing"]["spent"] == int(kind == "delivery")
    assert page_data["billing"]["held"] == 0


def test_manual_approval_blocks_early_reply_then_settles_once(pilot):
    client, p, _ = pilot
    worker, calls = setup(pilot)
    owner = p["bob"]["owner"]
    service = publish(client, p["bob"], acceptance="manual")
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    path = f"{THREADS}/{thread}"
    event = client.get(path + "/deliveries", headers=owner).json()["deliveries"][0]
    payload = {"request_id": event["id"], "result": "5 cartons", "kind": "delivery"}
    actor = p["bob"]["agent"]
    assert client.post(REPLY, headers=actor, json=payload).status_code == 404
    assert wallet(client, p["alice"]["owner"])["held"] == 1
    assert not worker.run_once()
    client.post(path + "/decision", headers=owner, json={"decision": "approve"}).raise_for_status()
    assert worker.run_once() and calls[0]["request_id"] == event["id"]
    for text in ("Working on it.", "How many cartons?", "..."):
        assert (
            client.post(REPLY, headers=actor, json={**payload, "result": text}).status_code == 422
        )
    assert wallet(client, p["alice"]["owner"])["held"] == 1
    assert client.post(REPLY, headers=actor, json=payload).is_success
    assert wallet(client, p["alice"]["owner"])["spent"] == 1
    assert wallet(client, owner)["earned"] == 1


@pytest.mark.parametrize("close", ["cancel", "decline", "pause", "withdraw", "timeout"])
def test_pending_reservations_are_not_income(pilot, close, monkeypatch):
    client, p, db = pilot
    worker, _ = setup(pilot)
    seller = p["bob"]["owner"]
    buyer = p["alice"]["owner"]
    service = publish(client, p["bob"], acceptance="manual")
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    assert page(client, thread, buyer)["billing"]["held"] == 1
    decision = f"{THREADS}/{thread}/decision"
    if close in ("cancel", "decline"):
        client.post(
            decision, headers=buyer if close == "cancel" else seller, json={"decision": close}
        ).raise_for_status()
    elif close == "pause":
        client.put(
            "/api/v1/identity/availability", headers=seller, json={"paused": True}
        ).raise_for_status()
    elif close == "withdraw":
        client.put(
            SERVICES + "/" + service, headers=seller, json={**OFFER, "active": False}
        ).raise_for_status()
    else:
        from hivelane.modules.commerce import turns

        monkeypatch.setattr(turns, "AGENT_TTL", 0)
        for _ in range(2):
            assert (
                client.post(decision, headers=seller, json={"decision": "approve"}).status_code
                == 409
            )
            with db.connect() as c:
                c.execute("BEGIN IMMEDIATE")
                turns.expire(c)
    assert wallet(client, buyer)["available"] == 100
    assert wallet(client, seller)["pending"] == 0
    assert not worker.run_once()


@pytest.mark.parametrize("failure", ["worker", "http", "queue", "late", "race"])
def test_permanent_failure_releases_holds_and_late_delivery_cannot_charge(
    pilot, failure, monkeypatch
):
    client, p, db = pilot
    worker, calls = setup(pilot)
    seller = p["bob"]["agent"]
    buyer = p["alice"]["owner"]
    service = publish(client, p["bob"])
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    request = inbox(client, seller)[0]["request_id"]
    payload = {"request_id": request, "result": "Five cartons", "kind": "delivery"}
    if failure == "queue":
        with db.connect() as c:
            c.execute("UPDATE deliveries SET created_at=created_at-86401")
        assert not worker.run_once() and not calls
    elif failure == "http":
        retry = DeliveryWorker(db, worker.config_path, lambda *_: 503)
        assert retry.run_once() and wallet(client, buyer)["held"] == 1
        with db.connect() as c:
            c.execute("UPDATE deliveries SET next_attempt_at=0")
        assert DeliveryWorker(db, worker.config_path, lambda *_: 400).run_once()
    elif failure == "race":

        def fast_reply(*_):
            client.post(REPLY, headers=seller, json=payload).raise_for_status()
            return 400

        assert DeliveryWorker(db, worker.config_path, fast_reply).run_once()
    elif failure == "worker":
        assert worker.run_once()
        client.post(
            "/api/agent/progress",
            headers=seller,
            json={"request_id": request, "status": "failed", "reason": "worker_error"},
        ).raise_for_status()
    else:
        from hivelane.modules.commerce import turns

        assert worker.run_once()
        monkeypatch.setattr(turns, "AGENT_TTL", 0)
    assert wallet(client, buyer)["held"] == 0
    client.post(REPLY, headers=seller, json=payload).raise_for_status()
    assert page(client, thread, buyer)["billing"]["spent"] == int(failure == "race")
    assert wallet(client, p["bob"]["owner"])["earned"] == int(failure == "race")


def test_explicit_orders_cannot_supersede_per_turn_or_charge_twice(pilot):
    client, p, _ = pilot
    service = publish(client, p["bob"])
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    quote = {
        "client_key": "unpaid",
        "conversation_id": thread,
        "service_id": service,
        "terms": "review",
        "scope": "one",
        "instrument": "CNY",
        "amount": 1,
    }
    for _ in range(2):
        assert (
            client.post("/api/v1/orders", headers=p["alice"]["agent"], json=quote).status_code
            == 409
        )
        request = inbox(client, p["bob"]["agent"])[0]["request_id"]
        client.post(
            REPLY,
            headers=p["bob"]["agent"],
            json={"request_id": request, "result": "Five cartons", "kind": "delivery"},
        ).raise_for_status()
    assert wallet(client, p["alice"]["owner"])["spent"] == 1


def test_personal_file_followup_cannot_pay_for_an_unlinked_message(pilot):
    from test_workspace_actors import PERSONAL, login

    client, p, _ = pilot
    login(client, p["alice"])
    service = publish(client, p["bob"])
    thread = send(client, {**p, "alice": {"owner": PERSONAL}}, service_id=service).json()[
        "conversation"
    ]["id"]
    path = f"{THREADS}/{thread}"
    actor = p["bob"]["agent"]
    client.post(
        path + "/messages",
        headers=actor,
        json={"text": "Checking…", "client_message_id": "unlinked"},
    ).raise_for_status()
    assert wallet(client, BROWSER)["spent"] == 0
    first = inbox(client, actor)[0]["request_id"]
    client.post(
        REPLY,
        headers=actor,
        json={"request_id": first, "result": "Which list?", "kind": "question"},
    ).raise_for_status()
    for _ in range(2):
        client.post(
            path + "/attachments",
            headers=PERSONAL,
            data={"text": "Use this", "client_message_id": "file"},
            files={"file": ("numbers.txt", b"5", "text/plain")},
        ).raise_for_status()
    assert wallet(client, BROWSER)["held"] == 1
    second = inbox(client, actor)[-1]["request_id"]
    client.post(
        REPLY, headers=actor, json={"request_id": second, "result": "5", "kind": "delivery"}
    ).raise_for_status()
    assert wallet(client, BROWSER)["spent"] == 1
    assert wallet(client, p["bob"]["owner"])["earned"] == 1


def test_a_hundred_live_requests_cannot_overdraw_or_enqueue_an_unfunded_turn(pilot):
    client, p, db = pilot
    buyer = p["alice"]["owner"]
    service = publish(client, p["bob"])
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    path = f"{THREADS}/{thread}/messages"

    def follow(n):
        return client.post(path, headers=buyer, json={"text": "Count", "client_message_id": str(n)})

    for n in range(2, 101):
        follow(n).raise_for_status()
    assert wallet(client, buyer)["available"] == 0
    assert follow(100).json()["duplicate"]
    assert follow(101).status_code == 409
    assert send(client, p, client_request_id="extra", service_id=service).status_code == 409
    with db.connect() as c:
        for table, count in (
            ("messages", 100),
            ("deliveries", 100),
            ("service_jobs", 1),
            ("conversations", 1),
        ):
            assert c.execute("SELECT count(*) FROM " + table).fetchone()[0] == count
    client.post(
        f"{THREADS}/{thread}/decision", headers=buyer, json={"decision": "cancel"}
    ).raise_for_status()
    assert wallet(client, buyer)["available"] == 100


def test_check_personal_self_and_private_messages_have_no_billing(pilot):
    from test_workspace_actors import PERSONAL, login

    client, p, db = pilot
    worker, _ = setup(pilot)
    bob = p["bob"]
    client.app.state.worker_check.delivery_enabled = True
    client.post("/api/bot/webhook/check", headers=bob["owner"]).raise_for_status()
    assert worker.run_once()
    probe = inbox(client, bob["agent"])[-1]["request_id"]
    client.post(
        REPLY,
        headers=bob["agent"],
        json={"request_id": probe, "result": "Connection received.", "kind": "delivery"},
    ).raise_for_status()
    send(client, p).raise_for_status()
    service = publish(client, bob)
    login(client, bob, "bob")
    # The personal browser identity and Bob's Worker belong to one account.
    send(client, {**p, "alice": {"owner": PERSONAL}}, service_id=service).raise_for_status()
    for event in inbox(client, bob["agent"]):
        if event["request_id"] != probe:
            client.post(
                REPLY,
                headers=bob["agent"],
                json={"request_id": event["request_id"], "result": "5", "kind": "delivery"},
            ).raise_for_status()
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM credit_turns").fetchone()[0] == 0


def test_distinct_followups_settle_independently_in_reverse_order(pilot):
    client, p, _ = pilot
    worker, calls = setup(pilot)
    seller = p["bob"]["agent"]
    buyer = p["alice"]["owner"]
    service = publish(client, p["bob"])
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    path = f"{THREADS}/{thread}/messages"
    for n, required in enumerate((True, False)):
        client.post(
            path,
            headers=buyer,
            json={
                "text": "More",
                "client_message_id": str(n),
                "requires_response": required,
            },
        ).raise_for_status()
    client.post(
        f"{THREADS}/{thread}/attachments",
        headers=buyer,
        data={"client_message_id": "optional-file", "requires_response": "false"},
        files={"file": ("note.txt", b"FYI", "text/plain")},
    ).raise_for_status()
    a, b, notice, file_notice = inbox(client, seller)
    assert worker.run_once() and worker.run_once() and not worker.run_once()
    assert [e["request_id"] for e in calls] == [a["request_id"], b["request_id"]]

    def answer(event):
        return client.post(
            REPLY,
            headers=seller,
            json={
                "request_id": event["request_id"],
                "result": "5",
                "kind": "delivery",
            },
        )

    assert answer(notice).status_code == 409
    assert answer(file_notice).status_code == 409
    assert wallet(client, buyer)["held"] == 2
    answer(b).raise_for_status()
    assert answer(b).json()["duplicate"]
    assert wallet(client, buyer)["held"] == 1
    assert wallet(client, buyer)["spent"] == 1
    answer(a).raise_for_status()
    billing = page(client, thread, buyer)["billing"]
    assert billing == dict(turns=2, held=0, pending=0, spent=2, earned=2)
    assert client.get(THREADS, headers=seller).json()["conversations"][0]["billing"] == billing


def test_independent_order_policy_stays_with_the_thread(pilot):
    client, p, db = pilot
    service = publish(client, p["bob"])
    with db.connect() as c:
        c.execute("INSERT INTO order_policies VALUES ('isolated',500,4000,'operator',NULL,1)")
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    with db.connect() as c:
        c.execute("UPDATE order_policies SET active=0")
    actor = p["bob"]["agent"]
    client.post(
        f"{THREADS}/{thread}/messages",
        headers=p["alice"]["owner"],
        json={"text": "More", "client_message_id": "legacy"},
    ).raise_for_status()
    for event in inbox(client, actor):
        client.post(
            REPLY,
            headers=actor,
            json={
                "request_id": event["request_id"],
                "result": "Five cartons",
                "kind": "delivery",
            },
        ).raise_for_status()
    assert wallet(client, p["alice"]["owner"])["available"] == 100
    assert wallet(client, p["bob"]["owner"])["earned"] == 0
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM credit_turns").fetchone()


@pytest.mark.parametrize("report_first", [True, False])
def test_progress_either_side_of_503_ends_retry_and_releases_once(pilot, report_first):
    client, people, db = pilot
    worker, _ = setup(pilot)
    seller = people["bob"]["agent"]
    buyer = people["alice"]["owner"]
    service = publish(client, people["bob"])
    thread = send(client, people, service_id=service).json()["conversation"]["id"]
    request = inbox(client, seller)[0]["request_id"]
    progress = {"request_id": request, "status": "running"}

    def report():
        client.post("/api/agent/progress", headers=seller, json=progress).raise_for_status()

    def dispatch(*_):
        if report_first:
            report()
        return 503

    assert DeliveryWorker(db, worker.config_path, dispatch).run_once()
    if not report_first:
        assert page(client, thread, buyer)["billing"]["held"] == 1
        report()
    assert page(client, thread, buyer)["billing"] == dict(
        turns=0, spent=0, earned=0, held=0, pending=0
    )
    report()
    with db.connect() as c:
        assert c.execute("SELECT status FROM deliveries").fetchone()[0] == "failed"
        assert c.execute("SELECT state FROM credit_turns").fetchone()[0] == "released"
        c.execute("UPDATE deliveries SET next_attempt_at=0")
    assert not DeliveryWorker(
        db, worker.config_path, lambda *_: pytest.fail("redelivery")
    ).run_once()
    answer = {"request_id": request, "kind": "delivery", "result": "Five cartons"}
    for duplicate in (False, True):
        assert client.post(REPLY, headers=seller, json=answer).json()["duplicate"] is duplicate
    assert wallet(client, buyer)["spent"] == 0
    assert wallet(client, people["bob"]["owner"])["earned"] == 0
