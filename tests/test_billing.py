"""Owners buy reports. Only verified Paddle payments grant time, never service credits."""

import hashlib
import hmac
import json
import time
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from test_account_settings import sign_in

from hivelane.config import Billing

ROOT = "/api/v1/billing"
HOOK = ROOT + "/webhook"
TX = "txn_" + "a" * 26
RENEW = "txn_" + "b" * 26
CUSTOMER = "ctm_" + "c" * 26
SUB = "sub_" + "s" * 26
PRICE = "pri_" + "m" * 26
ANNUAL = "pri_" + "y" * 26
SECRET = "pdl_ntfset_" + "a" * 32


def iso(when):
    return datetime.fromtimestamp(when, UTC).isoformat()


def webhook(client, kind, data, *, at=None, key=None, secret=SECRET):
    event = dict(
        event_type=kind,
        data=data,
        event_id=key or "evt_" + uuid4().hex[:26],
        occurred_at=iso(at or time.time()),
    )
    body = json.dumps(event).encode()
    ts = str(int(time.time()))
    digest = hmac.new(secret.encode(), ts.encode() + b":" + body, hashlib.sha256).hexdigest()
    return client.post(HOOK, headers={"paddle-signature": f"ts={ts};h1={digest}"}, content=body)


def payment(start, end, renew=False):
    return dict(
        id=RENEW if renew else TX,
        origin="subscription_recurring" if renew else "api",
        status="completed",
        customer_id=CUSTOMER,
        subscription_id=SUB,
        items=[{"price": {"id": PRICE}, "quantity": 1}],
        billing_period={"starts_at": iso(start), "ends_at": iso(end)},
        details={"totals": {"grand_total": "1000"}},
    )


def subscription(status="active", **data):
    return (
        dict(
            id=SUB,
            customer_id=CUSTOMER,
            status=status,
            items=[{"price": {"id": PRICE}, "quantity": 1}],
        )
        | data
    )


def login(client, name="alice"):
    sign_in(client, name)
    account = client.get("/api/me").json()["account_id"]
    client.headers["X-Hivelane-Account"] = account
    return account


def state(client):
    response = client.get(ROOT)
    response.raise_for_status()
    assert SECRET not in response.text and "pdl_sdbx" not in response.text
    return response.json()


def checkout(client, interval="monthly"):
    return client.post(ROOT + "/checkout", json={"interval": interval})


@pytest.fixture
def configured(pilot, monkeypatch):
    client, people, db = pilot
    cfg = Billing(
        environment="sandbox",
        api_key="pdl_sdbx_apikey_" + "k" * 32,
        client_token="test_" + "c" * 32,
        webhook_secret=SECRET,
        monthly=PRICE,
        yearly=ANNUAL,
        portal_id="cpl_" + "p" * 26,
    )
    client.app.state.settings = replace(client.app.state.settings, billing=cfg)
    calls = []

    def create(**kw):
        calls.append(kw)
        return TX if kw["price_id"] == PRICE else RENEW

    monkeypatch.setattr("hivelane.modules.commerce.paddle.create_transaction", create)
    monkeypatch.setattr(
        "hivelane.modules.commerce.paddle.cancel_transaction", lambda **kw: calls.append(kw)
    )
    login(client)
    return client, people, db, calls


def test_disabled_and_owner_only(pilot):
    client, p, _ = pilot
    assert client.get(ROOT).status_code == 401
    for token in ("agent", "owner"):
        assert client.get(ROOT, headers=p["alice"][token]).status_code == 403
    login(client)
    assert not state(client)["enabled"]
    assert checkout(client).status_code == 503
    assert webhook(client, "transaction.completed", {}).status_code == 404
    assert client.get(ROOT + "/report").status_code == 403


def test_checkout_pins_owner_price_and_reuses_draft(configured):
    client, _, _, calls = configured
    assert (
        client.post(
            ROOT + "/checkout", json={"interval": "monthly", "price_id": ANNUAL}
        ).status_code
        == 422
    )
    assert checkout(client, "bogus").status_code == 422
    assert checkout(client).json() == checkout(client).json() == {"transaction_id": TX}
    assert len(calls) == 1 and calls[0]["price_id"] == PRICE
    assert not state(client)["pro"] and state(client)["status"] == "pending"
    assert checkout(client, "yearly").json() == {"transaction_id": RENEW}
    assert calls[1]["transaction_id"] == TX and calls[2]["price_id"] == ANNUAL
    assert client.post(ROOT + "/discard", json={}).is_success
    assert calls[3]["transaction_id"] == RENEW and state(client)["status"] == "free"
    sign_in(client, "bob")
    assert checkout(client).status_code == 409


def test_paid_period_renewal_cancellation_and_owner_report(configured, monkeypatch):
    client, _, db, _ = configured
    alice = client.headers["X-Hivelane-Account"]
    bob = login(client, "bob")
    login(client)
    start = int(time.time()) - 100
    end = start + 30 * 86400
    new_end = end + 30 * 86400
    assert checkout(client).is_success
    created = subscription(transaction_id=TX)
    assert webhook(client, "subscription.created", created, at=start).is_success
    assert not state(client)["pro"]
    tx = payment(start, end)
    assert webhook(client, "transaction.completed", tx, secret="bad").status_code == 401
    assert not state(client)["pro"]
    for _ in range(2):
        assert webhook(
            client, "transaction.completed", tx, at=start + 2, key="evt_" + "x" * 26
        ).is_success
    assert state(client)["pro"] and state(client)["paid_until"] == iso(end)
    assert checkout(client).status_code == 409
    with db.connect() as c:
        for n, (buyer, seller, amount) in enumerate([(alice, bob, 100), (bob, alice, 50)]):
            c.execute(
                """INSERT INTO credit_turns VALUES(?,?,'skill','ref','private',?,?,1,?,
                      'settled',?,?)""",
                (str(n), str(n), buyer, seller, amount, start, time.time()),
            )
    rows = client.get(ROOT + "/report").json()["months"]
    assert len(rows) == 12 and rows[0]["spent"] == 1 and rows[0]["earned"] == 0.5
    assert "private" not in str(rows)
    assert "customer-portal.paddle.com/" in client.post(ROOT + "/portal", json={}).json()["url"]
    login(client, "bob")
    assert not state(client)["pro"]
    assert client.get(ROOT + "/report").status_code == 403
    assert client.post(ROOT + "/portal", json={}).status_code == 409
    login(client)
    renewal = payment(end, new_end, True)
    assert webhook(client, "transaction.completed", renewal, at=end).is_success
    assert webhook(client, "transaction.completed", tx, at=start + 2).is_success
    assert state(client)["paid_until"] == iso(new_end)
    change = subscription(scheduled_change={"action": "cancel", "effective_at": iso(new_end)})
    assert webhook(client, "subscription.updated", change, at=end + 3).is_success
    assert webhook(client, "subscription.updated", created, at=end + 2).is_success
    assert state(client)["cancel_at_period_end"]
    assert webhook(client, "subscription.canceled", subscription("canceled"), at=new_end).is_success
    assert state(client)["pro"]
    monkeypatch.setattr("hivelane.modules.commerce.subscriptions.now", lambda: new_end)
    assert not state(client)["pro"]
    assert client.get(ROOT + "/report").status_code == 403


def test_failure_out_of_order_and_recovery(configured, monkeypatch):
    client, _, _, _ = configured
    start = int(time.time()) - 600
    end = start + 1200
    checkout(client).raise_for_status()
    failed = payment(end, end + 1200, True) | {"status": "past_due"}
    assert webhook(client, "transaction.payment_failed", failed, at=end).is_success
    assert webhook(client, "transaction.completed", payment(start, end), at=start).is_success
    assert state(client)["status"] == "past_due" and state(client)["pro"]
    monkeypatch.setattr("hivelane.modules.commerce.subscriptions.now", lambda: end)
    assert not state(client)["pro"]
    assert webhook(
        client, "transaction.completed", payment(end, end + 1200, True), at=end + 1
    ).is_success
    assert state(client)["pro"] and state(client)["status"] == "active"
    assert webhook(client, "subscription.past_due", subscription("past_due"), at=end).is_success
    assert state(client)["status"] == "active"


def test_no_unpaid_or_foreign_grants_and_refund_replay(configured):
    client, _, _, _ = configured
    checkout(client).raise_for_status()
    start = int(time.time()) - 600
    tx = payment(start, start + 3600)
    for patch in (
        {"id": RENEW},
        {"items": [{"price": {"id": ANNUAL}, "quantity": 1}]},
        {"origin": "subscription_payment_method_change"},
        {"details": {"totals": {"grand_total": "0"}}},
    ):
        webhook(client, "transaction.completed", tx | patch)
        assert not state(client)["pro"]
    refund = dict(
        id="adj_" + "a" * 26, action="refund", status="approved", type="full", transaction_id=TX
    )
    assert webhook(client, "adjustment.updated", refund).is_success
    assert webhook(client, "transaction.completed", tx).is_success
    assert not state(client)["pro"]
    with client.app.state.auth.database.connect() as c:
        assert not c.execute("SELECT 1 FROM credit_turns").fetchone()


def test_cancel_closure_and_price_change(configured):
    client, _, _, _ = configured
    close = {"username": "alice", "current_password": "changed-test-password"}
    assert checkout(client, "yearly").is_success
    assert client.post("/api/account/delete", json=close).status_code == 409
    start = int(time.time()) - 100
    annual = payment(start, start + 365 * 86400) | {
        "id": RENEW,
        "items": [{"price": {"id": ANNUAL}, "quantity": 1}],
        "billing_period": None,
    }
    webhook(client, "transaction.completed", annual).raise_for_status()
    assert not state(client)["pro"]
    active = subscription(
        transaction_id=RENEW,
        items=annual["items"],
        current_billing_period={"starts_at": iso(start), "ends_at": iso(start + 365 * 86400)},
    )
    webhook(client, "subscription.created", active).raise_for_status()
    assert state(client)["pro"] and state(client)["interval"] == "yearly"
    assert client.post("/api/account/delete", json=close).status_code == 409
    cfg = client.app.state.settings
    client.app.state.settings = replace(
        cfg, billing=replace(cfg.billing, yearly="pri_" + "n" * 26, checkout_enabled=False)
    )
    webhook(
        client, "subscription.updated", active | {"scheduled_change": {"action": "cancel"}}
    ).raise_for_status()
    assert state(client)["cancel_at_period_end"]
    assert state(client)["pro"] and not state(client)["enabled"]
    assert client.post("/api/account/delete", json=close).status_code == 204


def test_no_excess_scope(configured, web_dir):
    from fastapi.testclient import TestClient

    from hivelane.main import create_app

    client, _, _, _ = configured
    cfg = replace(client.app.state.settings, web_dir=web_dir)
    with TestClient(create_app(cfg)) as web:
        for path in ("/app", "/sign-in"):
            csp = web.get(path).headers["Content-Security-Policy"]
            assert "https://cdn.paddle.com/paddle/v2/paddle.js" in csp
            assert "style-src-attr 'unsafe-inline'" in csp
            styles = csp.split("; style-src ")[1].split(";")[0]
            assert "sandbox-cdn.paddle.com/paddle/v2/assets/css/" in styles
            assert "'sha256-" in styles and "'unsafe-inline'" not in styles
            assert "https://sandbox-buy.paddle.com" in csp and "https://buy.paddle.com" not in csp
        for path in ("/", "/privacy"):
            assert "paddle" not in web.get(path).headers["Content-Security-Policy"]
    with TestClient(create_app(replace(cfg, billing=Billing()))) as web:
        assert "paddle" not in web.get("/app").headers["Content-Security-Policy"]
    with pytest.raises(ValueError):
        replace(cfg.billing, environment="production")
    with pytest.raises(ValueError):
        Billing(client_token="test_bad")


def test_provider_discards_draft_and_missing_dates_never_grant(configured):
    client, _, _, _ = configured
    checkout(client).raise_for_status()
    webhook(client, "transaction.canceled", dict(id=TX, status="canceled")).raise_for_status()
    assert state(client)["status"] == "free"
    checkout(client, "yearly").raise_for_status()
    created = subscription(transaction_id=RENEW, items=[{"price": {"id": ANNUAL}, "quantity": 1}])
    webhook(client, "subscription.created", created).raise_for_status()
    tx = payment(0, 100) | dict(id=RENEW, items=created["items"], billing_period=None)
    webhook(client, "transaction.completed", tx).raise_for_status()
    assert state(client)["status"] == "pending" and not state(client)["pro"]
    assert client.get(ROOT + "/report").status_code == 403


def test_reversed_dispute_restores_only_unrefunded_period(configured):
    client, _, _, _ = configured
    checkout(client).raise_for_status()
    start = int(time.time()) - 120
    webhook(client, "transaction.completed", payment(start, start + 1800)).raise_for_status()
    assert state(client)["pro"]

    def adjustment(action, n, status="approved"):
        webhook(
            client,
            "adjustment.updated",
            dict(action=action, type="full", transaction_id=TX, status=status),
            at=start + n,
        ).raise_for_status()

    adjustment("refund", 1, "pending_approval")
    assert state(client)["pro"]
    adjustment("chargeback", 2)
    assert not state(client)["pro"]
    adjustment("chargeback_reverse", 3)
    adjustment("chargeback", 2)
    assert state(client)["pro"]
    adjustment("refund", 4)
    adjustment("chargeback_reverse", 5)
    assert not state(client)["pro"]
