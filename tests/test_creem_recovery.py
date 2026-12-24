"""Synthetic checkout recovery and late payment reconciliation without a provider."""

from uuid import uuid4

from test_creem_refunds import _accounts

from hivelane.db import Database
from hivelane.infrastructure import migrations
from hivelane.modules.commerce import turns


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
