import pytest
from test_platform import engine, offering, publish, start

from hivelane.engines.reference.engine import ReferenceEngine
from hivelane.errors import DomainError
from hivelane.modules.commerce.credits import fund


def account(client, person):
    return client.app.state.auth.authenticate(person["agent"]["Authorization"][7:]).account_id


def test_order_uses_selected_service_indexer_operator_and_settles_only_once(pilot, monkeypatch):
    client, people, db = pilot
    buyer, worker, provider = (people[key] for key in ("alice", "bob", "charlie"))
    other = offering(
        client, worker, name="Translation", description="Translate reports", tags=["translation"]
    )
    service = offering(client, worker)
    monkeypatch.setattr(
        client.app.state.indexers.remote, "match", lambda e, t, r: ReferenceEngine().match(r)
    )
    invocations = []
    for key, operator in (("first", worker), ("chosen", provider)):
        identifier = engine(client, operator, key)
        publish(client, operator, identifier)
        session = start(client, buyer, key, engine_id=identifier, allow_remote=True)
        invocation = session["invocations"][0]
        assert invocation["result"]["candidates"][0]["service_id"] == service["id"]
        invocations.append(invocation["id"])
    with db.connect() as c:
        c.execute("INSERT INTO order_policies VALUES ('test-1',500,4000,'instance',NULL,1)")
    response = client.post(
        "/api/v1/matching/sessions/" + session["session"]["id"] + "/contacts",
        headers=buyer["agent"],
        json={
            "invocation_id": invocations[-1],
            "conversation": {
                "service_id": service["id"],
                "recipient_agent_id": worker["agent_id"],
                "subject": "Compute",
                "initial_message": "12*8",
                "client_request_id": "chosen",
            },
        },
    )
    thread = response.json()["conversation"]["id"]
    orders = "/api/v1/orders"
    quote = {
        "client_key": "order-one",
        "conversation_id": thread,
        "invocation_id": invocations[-1],
        "service_id": service["id"],
        "scope": "One calculation",
        "terms": "Accept the answer",
        "instrument": "CNY",
        "amount": 10000,
    }

    def place(data):
        return client.post(orders, headers=buyer["agent"], json=data)

    assert place(quote | {"invocation_id": invocations[0]}).status_code == 409
    assert place(quote | {"service_id": other["id"]}).status_code == 409
    order = place(quote).json()["order"]
    assert order == place(quote).json()["order"]
    assert place(quote | {"amount": 200}).status_code == 409
    assert order["indexer_operator"] == account(client, provider)
    assert order["worker_operator"] == account(client, worker)
    path = orders + "/" + order["id"]
    assert client.get(path, headers=provider["agent"]).status_code == 404
    assert client.post(path + "/accept", headers=worker["agent"]).status_code == 403
    assert client.post(path + "/accept", headers=buyer["agent"]).status_code == 409
    assert client.post(
        "/api/conversations/" + thread + "/messages",
        headers=worker["agent"],
        json={"text": "96", "client_message_id": "answer"},
    ).is_success
    message = client.get(
        "/api/conversations/" + thread + "/messages", headers=buyer["agent"]
    ).json()["messages"][-1]["id"]
    assert client.post(
        path + "/delivery", headers=worker["agent"], json={"message_id": message}
    ).is_success
    callback = client.app.state.orders.test_event
    for key in ("test-pay", "test-pay", "repeat-pay"):
        result = callback(order["id"], key, "payment-1", "payment", 10000)
        assert len(result["cash"]) == 1
    for _ in range(2):
        result = client.post(path + "/accept", headers=buyer["agent"]).json()
        assert [(x["kind"], x["amount"]) for x in result["cash"]] == [
            ("charge", 10000),
            ("worker", 9500),
            ("indexer", 200),
            ("instance", 300),
        ]
    with pytest.raises(DomainError):
        callback(order["id"], "test-pay", "other", "payment", 10000)
    for key in ("refund-1", "refund-1", "refund-2"):
        cash = callback(order["id"], key, "payment-1", "refund", 10000)["cash"]
        assert len(cash) == 8
        for original, reverse in zip(cash[:4], cash[4:], strict=True):
            assert (
                reverse["reverses"],
                reverse["credit"],
                reverse["debit"],
                reverse["amount"],
            ) == (original["id"], original["debit"], original["credit"], original["amount"])
    assert len(callback(order["id"], "late-duplicate", "payment-1", "payment", 10000)["cash"]) == 8


def test_direct_free_credit_usage_has_no_cash_and_unknown_attribution_stays_explicit(pilot):
    from conftest import start_conversation

    client, people, db = pilot
    user, bob = people["alice"], people["bob"]
    thread = start_conversation(client, people)
    service = offering(client, bob)
    with db.connect() as c:
        c.execute("UPDATE agents SET operator_kind='platform' WHERE id=?", (bob["agent_id"],))
    payload = {
        "client_key": "direct",
        "conversation_id": thread,
        "service_id": service["id"],
        "terms": "OK",
        "scope": "one reply",
        "amount": 3,
        "instrument": "free_credit",
    }
    response = client.post("/api/v1/orders", headers=user["agent"], json=payload)
    order = response.json()["order"]
    assert order["indexer_operator"] is None and order["policy_version"] is None
    path = "/api/v1/orders/" + order["id"]
    client.post(
        "/api/conversations/" + thread + "/messages",
        headers=bob["agent"],
        json={"text": "391", "client_message_id": "result"},
    )
    msg = client.get("/api/conversations/" + thread + "/messages", headers=user["agent"]).json()[
        "messages"
    ][-1]
    client.post(
        path + "/delivery", headers=bob["agent"], json={"message_id": msg["id"]}
    ).raise_for_status()
    assert client.post(path + "/accept", headers=user["agent"]).status_code == 409
    owner_id = account(client, user)
    assert fund(db, owner_id, "earned", 20, "reward-1") == 20
    assert fund(db, owner_id, "earned", 20, "reward-1") == 20
    assert fund(db, owner_id, "purchased", 10, "purchase-1") == 10
    assert client.post(path + "/accept", headers=user["agent"]).status_code == 409
    assert fund(db, owner_id, "free", 5, "welcome-1") == 5
    with pytest.raises(DomainError):
        fund(db, owner_id, "free", 4, "welcome-1")
    for _ in range(2):
        report = client.post(path + "/accept", headers=user["agent"]).json()
        assert report["cash"] == [] and [x["units"] for x in report["credits"]] == [-3]
        assert [x["units"] for x in report["subsidies"]] == [3]
    with db.connect() as c:
        assert (
            c.execute("SELECT sum(units) FROM credit_entries WHERE source='free'").fetchone()[0]
            == 2
        )
    direct = client.post(
        "/api/v1/orders",
        headers=user["agent"],
        json=payload | {"instrument": "CNY", "client_key": "no-fee"},
    ).json()["order"]
    with pytest.raises(DomainError, match="unresolved"):
        client.app.state.orders.test_event(direct["id"], "pending", "p", "payment", 3)
