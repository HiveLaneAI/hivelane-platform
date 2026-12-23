"""Synthetic verified receipts. Never call a provider or spend live funds."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.infrastructure import migrations
from hivelane.modules.commerce import refunds, turns

REFUND = dict(
    mode="live",
    refund_id="ref_one",
    event_id="evt_one",
    order_id="ord_one",
    transaction_id="tran_one",
    amount=100,
    total=525,
    currency="USD",
)


def _accounts(c):
    c.executemany(
        """INSERT INTO accounts (id,username,password_hash,created_at)
           VALUES(?,?,'test',1)""",
        [("client", "client"), ("author", "author")],
    )


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "app.db")
    db.initialize()
    with db.connect() as c:
        _accounts(c)
    return db


def _pay(c):
    c.execute(
        """INSERT INTO creem_checkouts
           (id,account_id,request_key,pack,product,price_cents,credits,created_at,checkout_id,
            checkout_url,order_id,transaction_id,event_id,paid_at,mode,paid_total,paid_currency)
           VALUES ('local','client','key','small','prod_a',500,100,1,'ch_one','url',
                   'ord_one','tran_one','evt_paid',2,'live',525,'USD')"""
    )
    turns.purchase(c, "client", 100, "local", mode="live")
    refunds.apply_pending(c, mode="live", order_id="ord_one", transaction_id="tran_one")


def test_upgrade_preserves_old_test_receipts_and_seals_mode(tmp_path, monkeypatch):
    db = Database(tmp_path / "old.db")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:32])
        db.initialize()
    with db.connect() as c:
        _accounts(c)
        c.execute(
            """INSERT INTO creem_checkouts VALUES
               ('old','client','key','old','prod_a',500,100,1,'ch_a','url',
                'ord_one','tran_one','evt_paid',2)"""
        )
        c.execute(
            """INSERT INTO creem_checkouts
               (id,account_id,request_key,pack,product,price_cents,credits,created_at)
               VALUES ('next','client','other','old','prod_a',500,100,3)"""
        )
        turns.purchase(c, "client", 100, "old")
    db.initialize()
    db.initialize()
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        assert [row[0] for row in c.execute("SELECT mode FROM creem_checkouts")] == ["test"] * 2
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE creem_checkouts SET mode='live' WHERE id='next'")
        assert turns.summary(c, "client")["available"] == 100
        with pytest.raises(DomainError):
            refunds.record(c, **REFUND)
        refunds.record(c, **(REFUND | dict(mode="test", amount=525)))
        assert turns.summary(c, "client")["available"] == 0
        assert [row["environment"] for row in turns.activity(c, "client")] == ["test", "test"]


@pytest.mark.parametrize("refund_first", (True, False))
def test_partial_refunds_conserve_credits_in_either_webhook_order(db, refund_first):
    remaining = REFUND | dict(refund_id="ref_two", event_id="evt_two", amount=425)
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if not refund_first:
            _pay(c)
        refunds.record(c, **REFUND)
        refunds.record(c, **REFUND)
        refunds.record(c, **(REFUND | dict(event_id="evt_retry")))
        if refund_first:
            assert turns.summary(c, "client")["available"] == 0
            assert turns.activity(c, "client") == []
            _pay(c)
        assert turns.summary(c, "client")["available"] == 80.96
        refunds.record(c, **remaining)
        refunds.record(c, **remaining)
        assert turns.summary(c, "client") == dict(earned=0, held=0, spent=0, pending=0, available=0)
        assert turns.activity(c, "author") == []
        history = turns.activity(c, "client")
        assert len(history) == 3
        assert all(r["environment"] == "live" and r["channel"] == "creem" for r in history)
        debits = [r for r in history if r["side"] == "refund"]
        assert sorted(r["amount"] for r in debits) == [19.04, 80.96]
        assert all(r["checkout_ref"] == "local" for r in debits)
        for key in ("order_id", "transaction_id", "refund_id", "event_id"):
            assert REFUND[key] not in str(history)
        assert c.execute("SELECT count(*) FROM cash_transfers").fetchone()[0] == 0
        assert c.execute("SELECT sum(hundredths) FROM credit_postings").fetchone()[0] == 0
        assert c.execute("SELECT revision FROM hosted_updates").fetchone()[0] == 3
        for table in ("creem_refunds", "creem_reversals"):
            with pytest.raises(sqlite3.IntegrityError):
                c.execute("DELETE FROM " + table)
            with pytest.raises(sqlite3.IntegrityError):
                c.execute("UPDATE " + table + " SET refund_id='replaced'")


def test_conflicts_and_over_refunds_leave_wallet_intact(db):
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        _pay(c)
        refunds.record(c, **REFUND)
        retry = REFUND | dict(event_id="evt_new", refund_id="ref_new")
        for changed in (
            dict(event_id="evt_one"),
            dict(event_id="evt_paid"),
            dict(refund_id="ref_one", amount=101),
            dict(order_id="ord_other"),
            dict(transaction_id="tran_other"),
            dict(mode="test"),
            dict(total=500),
            dict(currency="EUR"),
            dict(amount=426),
            dict(amount=-1),
            dict(amount=True),
            dict(amount=1.0),
        ):
            with pytest.raises(DomainError):
                refunds.record(c, **(retry | changed))
        assert turns.summary(c, "client")["available"] == 80.96
        assert c.execute("SELECT count(*) FROM creem_refunds").fetchone()[0] == 1


def test_concurrent_retries_without_order_id_reverse_only_once(db):
    def deliver(index):
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            refunds.record(c, **(REFUND | dict(order_id=None, event_id=f"evt_{index}")))

    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        _pay(c)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(deliver, range(8)))
    with db.connect() as c:
        assert len(turns.activity(c, "client")) == 2
        assert turns.summary(c, "client")["available"] == 80.96
        assert c.execute("SELECT revision FROM hosted_updates").fetchone()[0] == 2


def test_prior_spend_and_reservations_survive_a_full_refund(db):
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        _pay(c)
        for key in ("spent", "for_delivery", "for_release"):
            turns.reserve(c, key, "client", "author", "agent", key, "Project")
        turns.settle(c, "spent")
        refunds.record(c, **(REFUND | dict(amount=525)))
        assert turns.summary(c, "client") == dict(
            available=-3, held=2, spent=1, earned=0, pending=0
        )
        assert turns.settle(c, "for_delivery")
        assert turns.release(c, "for_release")
        assert turns.summary(c, "client") == dict(
            available=-2, held=0, spent=2, earned=0, pending=0
        )
        assert turns.summary(c, "author")["earned"] == 2
        with pytest.raises(DomainError, match="Insufficient"):
            turns.reserve(c, "new", "client", "author", "agent", "new", "Project")
        turns.grant_signup(c, "client")
        assert turns.summary(c, "client")["available"] == 98
        assert turns.reserve(c, "new", "client", "author", "agent", "new", "Project")


def test_refund_first_mismatch_rolls_back_entire_purchase(db):
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        refunds.record(c, **(REFUND | dict(total=500)))
    with pytest.raises(DomainError), db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        _pay(c)
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM creem_refunds").fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM credit_postings").fetchone()[0] == 0
        assert turns.summary(c, "client")["available"] == 0


def test_reversal_failure_allows_an_atomic_retry(db):
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        _pay(c)
        c.execute("""CREATE TRIGGER stop_reversal BEFORE INSERT ON creem_reversals
                     BEGIN SELECT RAISE(ABORT,'Synthetic failure'); END""")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        refunds.record(c, **REFUND)
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        assert c.execute("SELECT count(*) FROM creem_refunds").fetchone()[0] == 0
        assert turns.summary(c, "client")["available"] == 100
        c.execute("DROP TRIGGER stop_reversal")
        refunds.record(c, **REFUND)
        assert turns.summary(c, "client")["available"] == 80.96


@pytest.mark.parametrize("refund_first", (True, False))
def test_local_currency_uses_signed_transaction_total_and_both_ids(db, refund_first):
    local = REFUND | dict(currency="EUR", amount=133, total=400)
    remaining = local | dict(amount=267, event_id="evt_other", refund_id="ref_other")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if not refund_first:
            _pay(c)
        for changed in (dict(currency="eur"), dict(currency="E1R"), dict(order_id=None)):
            with pytest.raises(DomainError):
                refunds.record(c, **(local | changed))
        refunds.record(c, **local)
        if refund_first:
            _pay(c)
        assert turns.summary(c, "client")["available"] == 66.75
        for changed in (
            dict(currency="GBP"),
            dict(total=401),
            dict(order_id="ord_other"),
            dict(transaction_id="tran_other"),
        ):
            with pytest.raises(DomainError):
                refunds.record(c, **(remaining | changed))
        refunds.record(c, **remaining)
        assert turns.summary(c, "client")["available"] == 0
