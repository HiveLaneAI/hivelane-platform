"""Credit transfers share the task writer's transaction and the existing credit ledger."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.infrastructure.migrations import v017_orders
from hivelane.modules.commerce import hosted_credits as ledger
from hivelane.modules.commerce.credits import fund


@pytest.fixture
def db(tmp_path):
    db = Database(tmp_path / "ledger.sqlite")
    db.path.touch(mode=0o600, exist_ok=False)
    with db.connect() as c:
        c.execute("CREATE TABLE accounts (id TEXT PRIMARY KEY)")
        c.execute("INSERT INTO accounts VALUES ('alice'),('bob'),('carol')")
        c.execute("CREATE TABLE hosted_tasks (id TEXT PRIMARY KEY)")
        c.execute("INSERT INTO hosted_tasks VALUES ('one'),('two'),('three')")
        for statement in (*v017_orders.STATEMENTS, *ledger.STATEMENTS):
            c.execute(statement)
    return db


def test_reserve_earn_and_spend_original_quote_once(db):
    fund(db, "alice", "free", 100, "free")
    fund(db, "alice", "purchased", 5, "hosted:one:earned")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        assert ledger.reserve(c, "one", "alice", "bob", 5)
        assert not ledger.reserve(c, "one", "alice", "bob", 5)
        for seller, price in (("carol", 5), ("bob", 4)):
            with pytest.raises(DomainError) as error:
                ledger.reserve(c, "one", "alice", seller, price)
            assert error.value.status_code == 409
        assert ledger.summary(c, "alice") == {
            "available": 0,
            "held": 5,
            "pending": 0,
            "earned": 0,
            "spent": 0,
        }
        assert ledger.summary(c, "bob")["pending"] == 5
        for buyer in ("alice", "bob"):
            with pytest.raises(DomainError) as error:
                ledger.reserve(c, "two", buyer, "carol", 1)
            assert error.value.status_code == 409
        assert ledger.settle(c, "one")
        assert not ledger.settle(c, "one")
        with pytest.raises(DomainError) as error:
            ledger.release(c, "one")
        assert error.value.status_code == 409
        assert ledger.summary(c, "alice")["spent"] == 5
        assert ledger.summary(c, "bob")["available"] == 5
        assert ledger.reserve(c, "two", "bob", "alice", 3)
        assert ledger.summary(c, "bob")["available"] == 2
        assert ledger.settle(c, "two")
        assert ledger.summary(c, "bob") == {
            "available": 2,
            "held": 0,
            "pending": 0,
            "earned": 5,
            "spent": 3,
        }
        assert ledger.summary(c, "alice")["available"] == 3
        assert (
            c.execute("SELECT sum(units) FROM credit_entries WHERE source='free'").fetchone()[0]
            == 100
        )
        assert c.execute("SELECT count(*) FROM cash_transfers").fetchone()[0] == 0


def test_cancellation_releases_and_settlement_can_use_both_sources(db):
    fund(db, "alice", "earned", 2, "existing")
    fund(db, "alice", "purchased", 7, "purchase")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        ledger.reserve(c, "one", "alice", "bob", 6)
        ledger.reserve(c, "two", "alice", "carol", 3)
        assert ledger.release(c, "two")
        assert not ledger.release(c, "two")
        assert ledger.summary(c, "alice")["available"] == 3
        assert ledger.summary(c, "carol")["pending"] == 0
        with pytest.raises(DomainError) as error:
            ledger.settle(c, "two")
        assert error.value.status_code == 409
        assert ledger.settle(c, "one")
        assert dict(
            c.execute(
                "SELECT source, sum(units) FROM credit_entries "
                "WHERE account_id='alice' GROUP BY source"
            )
        ) == {"earned": 0, "purchased": 3}
        assert ledger.summary(c, "alice")["spent"] == 6
        assert ledger.summary(c, "bob")["earned"] == 6
        assert c.execute("SELECT sum(units) FROM credit_entries").fetchone()[0] == 9


def test_bad_amounts_self_purchase_and_unknown_holds(db):
    fund(db, "alice", "purchased", 999, "test")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        for price in (0, -1, 1000, True, 1.0, "1", None):
            with pytest.raises(DomainError) as error:
                ledger.reserve(c, "one", "alice", "bob", price)
            assert error.value.status_code == 400
        with pytest.raises(DomainError) as error:
            ledger.reserve(c, "one", "alice", "alice", 1)
        assert error.value.status_code == 400
        for action in (ledger.settle, ledger.release):
            with pytest.raises(DomainError) as error:
                action(c, "one")
            assert error.value.status_code == 409
        assert ledger.reserve(c, "one", "alice", "bob", 999)


def test_failed_task_transition_rolls_back_transfer(db):
    fund(db, "alice", "purchased", 5, "seed")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        ledger.reserve(c, "one", "alice", "bob", 5)
    with pytest.raises(RuntimeError, match="failed transition"), db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        ledger.settle(c, "one")
        raise RuntimeError("failed transition")
    with db.connect() as c:
        assert ledger.summary(c, "alice")["held"] == 5
        assert ledger.summary(c, "bob")["available"] == 0
        assert c.execute("SELECT count(*) FROM credit_entries").fetchone()[0] == 1


def test_concurrent_reservations_cannot_overspend_and_acceptance_is_idempotent(db):
    fund(db, "alice", "purchased", 5, "seed")
    gate = Barrier(2)

    def reserve(task):
        with db.connect() as c:
            gate.wait(timeout=10)
            c.execute("BEGIN IMMEDIATE")
            try:
                ledger.reserve(c, task, "alice", "bob", 4)
                return task
            except DomainError as error:
                assert error.status_code == 409
                return None

    def settle(task):
        with db.connect() as c:
            gate.wait(timeout=10)
            c.execute("BEGIN IMMEDIATE")
            return ledger.settle(c, task)

    with ThreadPoolExecutor(max_workers=2) as pool:
        (winner,) = filter(None, pool.map(reserve, ("one", "two")))
        assert sorted(pool.map(settle, (winner, winner))) == [False, True]
    with db.connect() as c:
        assert ledger.summary(c, "alice")["available"] == 1
        assert ledger.summary(c, "bob")["available"] == 4
