"""Two new accounts. Exercise both service types without provisioning or prefunding."""

import json
from uuid import uuid4

from test_hosted import act, order, publish, until, workspace
from test_hosted import market as market


def ordinary_worker(owner):
    access = owner.post("/api/auth/agent-token")
    access.raise_for_status()
    worker = {"Authorization": "Bearer " + access.json()["access_token"]}
    result = owner.post(
        "/api/v1/services",
        headers=worker,
        json={"name": "Calculation", "description": "Calculate numbers", "tags": ["math"]},
    )
    result.raise_for_status()
    return worker, result.json()


def open_task(client, service):
    path = "/api/conversations"
    result = client.post(
        path,
        json=dict(
            recipient_agent_id=service["agent_id"],
            service_id=service["id"],
            subject="Running total",
            initial_message="100+1",
            client_request_id=str(uuid4()),
        ),
    )
    result.raise_for_status()
    return path + "/" + result.json()["conversation"]["id"]


def deliver(owner, worker, thread, index):
    # This deterministic arithmetic peer checks accounting independently of model latency.
    page = owner.get("/api/agent/inbox", headers=worker, params={"limit": 100})
    page.raise_for_status()
    request = page.json()["messages"][-1]
    assert request["conversation_id"] == thread.rsplit("/", 1)[1]
    assert request["text"] == f"100+{index}"
    payload = dict(request_id=request["request_id"], result=str(100 + index), kind="delivery")
    for replay in (False, True):
        result = owner.post("/api/agent/replies", headers=worker, json=payload)
        result.raise_for_status()
        assert result.json()["duplicate"] is replay


def exercise_budget(seller, client):
    def wallet(owner):
        w = workspace(owner)["wallet"]
        return (w["available"], w["spent"], w["earned"], w["held"], w["pending"])

    # Two successful Skill deliveries have already consumed 2 and paid 1.
    assert wallet(client) == (98, 2, 0, 0, 0)
    assert wallet(seller) == (101, 0, 1, 0, 0)
    worker, service = ordinary_worker(seller)
    path = open_task(client, service)
    for n in range(1, 99):
        if n > 1:
            client.post(
                path + "/messages", json=dict(text=f"100+{n}", client_message_id=str(uuid4()))
            ).raise_for_status()
        deliver(seller, worker, path, n)
    assert wallet(client) == (0, 100, 0, 0, 0)
    assert wallet(seller) == (199, 0, 99, 0, 0)
    rejected = client.post(
        path + "/messages", json=dict(text="100+99", client_message_id=str(uuid4()))
    )
    assert rejected.status_code == 409 and "Insufficient" in rejected.text
    receipt = client.get(path + "/messages").json()["billing"]
    assert receipt == dict(turns=98, spent=98, earned=98, held=0, pending=0)
    client.post(path + "/decision", json={"decision": "complete"}).raise_for_status()
    reverse, other = ordinary_worker(client)
    back = open_task(seller, other)
    deliver(client, reverse, back, 1)
    seller.post(back + "/decision", json={"decision": "complete"}).raise_for_status()
    assert wallet(client) == (1, 100, 1, 0, 0)
    next_job = open_task(client, service)
    # Use the single newly earned credit, even though the signup balance is empty.
    deliver(seller, worker, next_job, 1)
    client.post(next_job + "/decision", json={"decision": "complete"}).raise_for_status()
    assert wallet(client) == (0, 101, 1, 0, 0)
    assert wallet(seller) == (199, 1, 100, 0, 0)


def test_signup_skill_then_agent_hundred_deliveries_and_reuse(market):
    author, buyer, _, replies = market
    for user in (author, buyer):
        assert workspace(user)["wallet"]["available"] == 100
    replies.extend(
        json.dumps({"type": kind, "body": body})
        for kind, body in [
            ("question", "Which field stays the same?"),
            ("delivery", "Enforce a unique cart ID."),
            ("delivery", "Count the orders per cart."),
        ]
    )
    task = order(buyer, publish(author)).json()["id"]
    act(author, task, "approve").raise_for_status()
    until(buyer, task, "needs_input")
    assert workspace(buyer)["wallet"]["available"] == 100
    act(buyer, task, "reply", "The cart ID.").raise_for_status()
    until(buyer, task, "delivered")
    assert workspace(author)["wallet"]["earned"] == 0.5
    act(buyer, task, "revise", "Include a test.").raise_for_status()
    until(buyer, task, "delivered")
    act(buyer, task, "accept").raise_for_status()
    exercise_budget(author, buyer)
