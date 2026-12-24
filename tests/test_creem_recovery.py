"""Synthetic checkout recovery and late payment reconciliation without a provider."""

import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import pytest
from test_account_settings import CONFIRM
from test_creem import DATA, PAY, enable_live, live_order, receipt, reversal, send
from test_creem import sandbox as sandbox
from test_creem_refunds import _accounts

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.infrastructure import migrations
from hivelane.modules.commerce import creem, topups, turns


def test_upgrade_preserves_receipts_and_marks_unbound_quotes_as_ambiguous(tmp_path, monkeypatch):
    db = Database(tmp_path / "before-recovery.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:38])
        db.initialize()
    unbound, pending = str(uuid4()), str(uuid4())
    with db.connect() as c:
        _accounts(c)
        c.execute(
            """INSERT INTO creem_checkouts
               (id,account_id,request_key,pack,product,price_cents,credits,created_at,checkout_id,
                checkout_url,order_id,transaction_id,event_id,paid_at,mode,paid_total,paid_currency)
               VALUES ('local','client','key','small','prod_a',500,100,1,'ch_one','url',
                       'ord_one','tran_one','evt_paid',2,'live',525,'USD')"""
        )
        turns.purchase(c, "client", 100, "local", mode="live")
        c.executemany(
            """INSERT INTO creem_checkouts
               (id,account_id,request_key,pack,product,price_cents,credits,
                created_at,checkout_id,checkout_url)
               VALUES (?,'client',?,'standard','prod_standard',2500,275,1,?,?)""",
            [
                (unbound, "interrupted", None, None),
                (pending, "pending", "ch_link", "https://checkout.creem.io/ch_link"),
            ],
        )
        before = list(c.execute("SELECT * FROM creem_checkouts ORDER BY id"))
    db.initialize()
    db.initialize()
    with db.connect() as c:
        assert list(c.execute("SELECT * FROM creem_checkouts ORDER BY id")) == before
        assert dict(c.execute("SELECT checkout_ref,needs_lookup FROM creem_creation")) == {
            unbound: 1
        }
        assert dict(c.execute("SELECT id,review FROM creem_receipts")) == {"local": None}
        assert turns.summary(c, "client")["available"] == 100
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


def close(client):
    return client.post("/api/account/delete", json=CONFIRM | {"username": "alice"})


def advance(monkeypatch, seconds):
    now = time.time() + seconds
    monkeypatch.setattr(time, "time", lambda: now)


@pytest.mark.parametrize("refund_first", [True, False])
def test_closed_account_has_one_traceable_receipt_and_no_wallet_postings(
    sandbox, monkeypatch, refund_first
):
    client, db, calls, _ = sandbox
    enable_live(sandbox)
    key = DATA | {"environment": "live"}
    client.post(PAY, json=key).raise_for_status()
    event = live_order(calls)
    order = event["object"]["order"]
    ref = event["object"]["request_id"]
    refund = reversal(event)
    refund["object"]["refund_amount"] = order["amount_paid"] // 2
    original = client.headers["X-Hivelane-Account"]
    with db.connect() as c:
        before = turns.summary(c, original)
    blocked = close(client)
    assert blocked.status_code == 409 and "minutes" in blocked.text
    advance(monkeypatch, 1801)
    assert client.post(PAY, json=key).status_code == 409
    assert len(calls) == 2
    assert close(client).status_code == 204
    client.app.state.store.create_account("alice", "new-synthetic-password", "New Alice")
    if refund_first:
        send(client, refund).raise_for_status()
    send(client, event).raise_for_status()
    send(client, event | dict(id="evt_replay")).raise_for_status()
    send(client, refund).raise_for_status()
    last = refund | dict(id="evt_last", object=refund["object"] | dict(id="ref_last"))
    send(client, last).raise_for_status()
    send(client, last).raise_for_status()
    extra = refund | dict(id="evt_extra", object=refund["object"] | dict(id="ref_extra"))
    assert send(client, extra).status_code == 409
    with db.connect() as c:
        review = c.execute("SELECT * FROM creem_payment_review").fetchall()
        assert len(review) == 1
        assert review[0]["reason"] == "closed_account"
        assert review[0]["checkout_ref"] == ref
        assert review[0]["order_id"] == order["id"]
        assert review[0]["event_id"] == event["id"]
        assert review[0]["paid_total"] == order["amount_paid"]
        assert (
            c.execute("SELECT sum(amount) FROM creem_refunds").fetchone()[0] == order["amount_paid"]
        )
        assert c.execute("SELECT count(*) FROM creem_reversals").fetchone()[0] == 0
        assert (
            c.execute("SELECT count(*) FROM credit_postings WHERE channel='creem'").fetchone()[0]
            == 0
        )
        assert (
            c.execute("SELECT count(*) FROM credit_entries WHERE source='purchased'").fetchone()[0]
            == 0
        )
        new_account = c.execute("SELECT id FROM accounts WHERE username='alice'").fetchone()[0]
        assert original != new_account
        for account in (original, new_account):
            assert turns.summary(c, account) == before
            assert all(row["channel"] != "creem" for row in turns.activity(c, account))
        for sql in (
            "DELETE FROM creem_payment_review",
            "UPDATE creem_payment_review SET paid_total=1",
            "UPDATE creem_checkouts SET request_key='other'",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                c.execute(sql)


@pytest.mark.parametrize("close_first", [True, False])
def test_receipt_and_closure_serialize_under_the_same_writer(sandbox, monkeypatch, close_first):
    client, db, calls, _ = sandbox
    client.post(PAY, json=DATA).raise_for_status()
    event = receipt(calls)
    advance(monkeypatch, 1801)
    entered, resume = Event(), Event()
    target, method = (
        (client.app.state.endpoints, "remove_agents") if close_first else (turns, "purchase")
    )
    original = getattr(target, method)

    def pause(*args, **kwargs):
        entered.set()
        assert resume.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(target, method, pause)
    with ThreadPoolExecutor(2) as pool:
        if close_first:
            closing = pool.submit(close, client)
        else:
            paying = pool.submit(topups.record, db, event)
        try:
            assert entered.wait(5)
            if close_first:
                paying = pool.submit(topups.record, db, event)
            else:
                closing = pool.submit(close, client)
        finally:
            resume.set()
        paying.result()
        assert closing.result().status_code == (204 if close_first else 409)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: topups.record(db, event), range(8)))
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM creem_receipts").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM creem_payment_review").fetchone()[0] == int(
            close_first
        )
        posts = c.execute("SELECT hundredths FROM credit_postings WHERE channel='creem'")
        assert [p[0] for p in posts] == ([] if close_first else [27500])
    if not close_first:
        advance(monkeypatch, 301)
        assert close(client).status_code == 204


def test_reviewed_receipt_cannot_settle_again_on_another_account(sandbox, monkeypatch):
    from test_account_settings import sign_in

    client, db, calls, _ = sandbox
    client.post(PAY, json=DATA).raise_for_status()
    old = receipt(calls)
    advance(monkeypatch, 1801)
    assert close(client).status_code == 204
    send(client, old).raise_for_status()
    sign_in(client, "bob")
    client.headers["X-Hivelane-Account"] = client.get("/api/me").json()["account_id"]
    client.post(PAY, json=DATA).raise_for_status()
    new = receipt(calls)
    assert send(client, new | dict(id=old["id"])).status_code == 409
    for key in ("id", "transaction"):
        conflict = new["object"]["order"] | {key: old["object"]["order"][key]}
        event = new | {"object": new["object"] | {"order": conflict}}
        assert send(client, event).status_code == 409
    send(client, new).raise_for_status()
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM creem_receipts").fetchone()[0] == 2
        assert c.execute("SELECT count(*) FROM creem_payment_review").fetchone()[0] == 1
        assert (
            c.execute("SELECT count(*) FROM credit_entries WHERE source='purchased'").fetchone()[0]
            == 1
        )


@pytest.mark.parametrize("stall", ["GET", "POST"])
def test_only_the_new_holder_can_finish_an_expired_creation_lease(sandbox, monkeypatch, stall):
    client, db, calls, _ = sandbox
    started, resume = Event(), Event()
    request = creem._request

    def slow(*args):
        response = request(*args)
        if args[1] == stall and not started.is_set():
            started.set()
            assert resume.wait(10)
        return response

    monkeypatch.setattr(creem, "_request", slow)
    with ThreadPoolExecutor(1) as pool:
        original = pool.submit(client.post, PAY, json=DATA)
        try:
            assert started.wait(5)
            with db.connect() as c:
                c.execute("PRAGMA busy_timeout=0")
                c.execute("BEGIN IMMEDIATE")
                ref = c.execute("SELECT id FROM creem_checkouts").fetchone()[0]
            assert client.post(PAY, json=DATA).status_code == 409
            advance(monkeypatch, 61)
            assert client.post(PAY, json=DATA | {"pack_id": "plus"}).status_code == 409
            if stall == "POST":
                assert client.post(PAY, json=DATA).status_code == 409
                topups.recover_pending(db, client.app.state.settings.creem, ref, "ch_2")
            recovered = client.post(PAY, json=DATA)
            recovered.raise_for_status()
        finally:
            resume.set()
        assert original.result().status_code == 409
    assert client.post(PAY, json=DATA).json() == recovered.json()
    assert [body["request_id"] for method, _, body in calls if method == "POST"] == [ref]
    if stall == "POST":
        assert calls[-1] == ("GET", "/v1/checkouts?checkout_id=ch_2", {})
    with db.connect() as c:
        assert not c.execute("SELECT * FROM creem_creation").fetchone()
        assert (
            c.execute("SELECT checkout_url FROM creem_checkouts").fetchone()[0]
            == recovered.json()["checkout_url"]
        )
    send(client, receipt(calls)).raise_for_status()
    with db.connect() as c:
        assert (
            c.execute("SELECT count(*) FROM credit_postings WHERE channel='creem'").fetchone()[0]
            == 1
        )


def test_missing_provider_reply_recovers_only_a_verified_pending_page(sandbox, monkeypatch):
    client, db, calls, options = sandbox
    request = creem._request

    def crash(*args):
        response = request(*args)
        if args[1] == "POST":
            raise RuntimeError("interrupted after submission")
        return response

    with monkeypatch.context() as patch:
        patch.setattr(creem, "_request", crash)
        with pytest.raises(RuntimeError, match="interrupted after submission"):
            client.post(PAY, json=DATA)
    db.initialize()
    advance(monkeypatch, 61)
    options["lookup_status"] = 404
    ref = calls[1][2]["request_id"]
    config = client.app.state.settings.creem
    assert client.post(PAY, json=DATA).status_code == 409 and len(calls) == 2
    with pytest.raises(DomainError):
        topups.recover_pending(db, config, ref, "ch_2")
    options["lookup_status"] = 200
    for invalid in (
        dict(id="ch_another"),
        dict(request_id=None),
        dict(request_id="another"),
        dict(mode="prod"),
        dict(units=2),
        dict(status="completed"),
        dict(product="prod_plus"),
        dict(checkout_url="https://invalid.example/ch_2"),
    ):
        options["lookup"] = invalid
        with pytest.raises(DomainError):
            topups.recover_pending(db, config, ref, "ch_2")
    options["lookup"] = {}
    topups.recover_pending(db, config, ref, "ch_2")
    with pytest.raises(DomainError):
        topups.recover_pending(db, config, ref, "ch_2")
    assert client.post(PAY, json=DATA).json() == {"checkout_url": "https://checkout.creem.io/ch_2"}
    assert len([op for op, _, _ in calls if op == "POST"]) == 1


def test_verified_payment_before_provider_binding_goes_to_review(sandbox, monkeypatch):
    client, db, calls, _ = sandbox
    request = creem._request

    def early_payment(*args):
        response = request(*args)
        if args[1] == "POST":
            topups.record(db, receipt(calls))
        return response

    monkeypatch.setattr(creem, "_request", early_payment)
    assert client.post(PAY, json=DATA).status_code == 409
    assert client.post(PAY, json=DATA).status_code == 409
    assert len(calls) == 2
    send(client, receipt(calls)).raise_for_status()
    with db.connect() as c:
        assert not c.execute("SELECT * FROM creem_creation").fetchone()
        assert c.execute("SELECT review FROM creem_receipts").fetchone()[0] == "unbound_checkout"
        assert c.execute("SELECT checkout_url FROM creem_checkouts").fetchone()[0] is None
        assert not c.execute("SELECT * FROM credit_postings WHERE channel='creem'").fetchone()
