"""Reconcile verified Creem refunds against the original, sealed checkout only."""

import re
import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.modules.commerce import turns


def _conflict():
    return DomainError(409, "Refund does not match the original payment.")


def _payment(c, mode, transaction_id, order_id):
    row = c.execute(
        "SELECT * FROM creem_receipts WHERE transaction_id=? OR order_id=?",
        (transaction_id, order_id),
    ).fetchone()
    if row and (
        row["mode"] != mode
        or row["transaction_id"] != transaction_id
        or (order_id is not None and order_id != row["order_id"])
    ):
        raise _conflict()
    return row


def _verify_total(payment, total, currency, order_id):
    # A localized transaction can be charged and refunded in a different currency
    # than the USD catalog. Require both identifiers and use the signed gross
    # transaction amount, never compare unlike currencies or infer an FX rate.
    if currency != (payment["paid_currency"] or "USD"):
        if order_id != payment["order_id"]:
            raise _conflict()
        return
    if payment["paid_total"] is None:
        # Pre-v33 test orders have no recorded tax. The signed transaction
        # supplies the gross amount, which cannot be below the original price.
        if payment["mode"] != "test" or total < payment["price_cents"]:
            raise _conflict()
    elif payment["paid_total"] != total:
        raise _conflict()


def record(c, *, mode, event_id, refund_id, transaction_id, amount, total, currency, order_id=None):
    """Record a successful refund. Both amounts use the same currency's minor units."""
    turns._writer(c)
    if not (
        mode in ("test", "live")
        and isinstance(currency, str)
        and re.fullmatch(r"[A-Z]{3}", currency)
        and (currency == "USD" or order_id)
        and type(amount) is int
        and type(total) is int
        and 0 < amount <= total < 2**63
        and transaction_id
        and refund_id
        and event_id
    ):
        raise DomainError(400, "Invalid refund receipt.")
    payment = _payment(c, mode, transaction_id, order_id)
    if payment:
        _verify_total(payment, total, currency, order_id)
    if c.execute("SELECT 1 FROM creem_receipts WHERE event_id=?", (event_id,)).fetchone():
        raise _conflict()

    # A redelivery may have a new event ID. Only one credit reversal per refund ID.
    existing = c.execute(
        """SELECT * FROM creem_refunds WHERE transaction_id=? OR order_id=?
           OR refund_id=? OR event_id=?""",
        (transaction_id, order_id, refund_id, event_id),
    ).fetchall()
    duplicate = False
    for r in existing:
        if (
            r["mode"] != mode
            or r["transaction_id"] != transaction_id
            or (order_id and r["order_id"] and r["order_id"] != order_id)
            or r["total"] != total
            or r["currency"] != currency
            or (r["event_id"] == event_id and r["refund_id"] != refund_id)
        ):
            raise _conflict()
        if r["refund_id"] == refund_id:
            if r["amount"] != amount:
                raise _conflict()
            duplicate = True
    if duplicate:
        return
    if sum(r["amount"] for r in existing) + amount > total:
        raise _conflict()
    c.execute(
        """INSERT INTO creem_refunds
           (refund_id,event_id,mode,order_id,transaction_id,amount,total,currency,received_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (refund_id, event_id, mode, order_id, transaction_id, amount, total, currency, time.time()),
    )
    if payment:
        apply_pending(c, mode=mode, transaction_id=transaction_id, order_id=payment["order_id"])


def apply_pending(c, *, mode, order_id, transaction_id):
    """Run in the checkout or refund writer so reversed credits never become spendable."""
    turns._writer(c)
    payment = _payment(c, mode, transaction_id, order_id)
    if not payment:
        raise _conflict()
    rows = c.execute(
        """SELECT f.*,r.hundredths FROM creem_refunds f
           LEFT JOIN creem_reversals r ON r.refund_id=f.refund_id
           WHERE f.transaction_id=? OR f.order_id=? OR f.event_id=? ORDER BY f.rowid""",
        (transaction_id, order_id, payment["event_id"]),
    ).fetchall()
    refunded = debited = 0
    for r in rows:
        if (
            r["transaction_id"] != transaction_id
            or r["mode"] != mode
            or (r["order_id"] and r["order_id"] != order_id)
            or r["event_id"] == payment["event_id"]
        ):
            raise _conflict()
        _verify_total(payment, r["total"], r["currency"], r["order_id"])
        # A payment held for review never funded the wallet. Validate and
        # retain each refund without creating a compensating wallet debit.
        if payment["review"]:
            continue
        refunded += r["amount"]
        if r["hundredths"] is not None:
            debited += r["hundredths"]
            continue
        # Round only the cumulative proportion down to hundredths. The final
        # refund always reverses exactly the original grant, including any dust.
        target = payment["credits"] * 100 * refunded // r["total"]
        c.execute(
            """INSERT INTO creem_reversals (id,refund_id,checkout_ref,hundredths,posted_at)
               VALUES (?,?,?,?,?)""",
            (str(uuid4()), r["refund_id"], payment["id"], target - debited, time.time()),
        )
        debited = target
        turns._notify(c, payment["account_id"])
