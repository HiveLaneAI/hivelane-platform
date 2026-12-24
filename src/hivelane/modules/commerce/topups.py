"""Signed-in account owners can start a one-time checkout."""

import sqlite3
import time
from math import ceil
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.commerce import creem, refunds, turns

# Local limits on URL reuse and closure. Neither invalidates a provider page.
CHECKOUT_WINDOW = 30 * 60
RECENT_PAYMENT = 5 * 60

PACKS = {
    "starter": (1000, 100),
    "standard": (2500, 275),
    "plus": (5000, 600),
}


def overview(config):
    return dict(
        provider="creem",
        enabled=config.enabled,
        environment=config.environment,
        packs=[
            dict(id=key, price_cents=price, credits=credits, currency="USD")
            for key, (price, credits) in PACKS.items()
        ],
    )


def check_closure(c, account):
    """Serialize account closure with receipt posting under the account writer."""
    now = time.time()
    latest = c.execute(
        """SELECT max(CASE WHEN paid_at IS NULL THEN created_at+? ELSE paid_at+? END)
           FROM creem_checkouts q WHERE account_id=? AND NOT EXISTS
           (SELECT 1 FROM creem_payment_review WHERE checkout_ref=q.id)""",
        (CHECKOUT_WINDOW, RECENT_PAYMENT, account),
    ).fetchone()[0]
    if latest and latest > now:
        minutes = ceil((latest - now) / 60)
        unit = "minute" if minutes == 1 else "minutes"
        raise DomainError(
            409,
            "Close any open Creem payment pages and check your Credits for recent payments. "
            f"Retry account closure in {minutes} {unit}.",
        )


def checkout(owner, settings, pack_id, request_id, environment):
    config = settings.creem
    if not config.enabled:
        raise DomainError(503, "Credit checkout is unavailable.")
    if environment != config.environment:
        raise DomainError(409, "The payment environment has changed. Refresh before purchasing.")
    rate_limit(owner.database, "creem:" + owner.id, 12, 300)
    price, credits = PACKS[pack_id]
    product = getattr(config, pack_id)
    # Only the server-generated reference leaves the instance. Reserve the retry key
    # under a writer lock, then release that lock before the provider calls.
    ref = str(uuid4())
    with owner.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        owner.current(c)
        prior = c.execute(
            "SELECT * FROM creem_checkouts WHERE account_id=? AND request_key=?",
            (owner.id, request_id),
        ).fetchone()
        if prior:
            if (
                prior["pack"] != pack_id
                or prior["paid_at"] is not None
                or prior["product"] != product
                or prior["mode"] != environment
                or prior["price_cents"] != price
                or prior["credits"] != credits
            ):
                raise DomainError(409, "This checkout request has already been used.")
            if prior["created_at"] + CHECKOUT_WINDOW <= time.time():
                raise DomainError(409, "Checkout expired. Check your Credits before buying again.")
            if not prior["checkout_id"]:
                raise DomainError(409, "The checkout is being prepared.")
            return {"checkout_url": prior["checkout_url"]}
        c.execute(
            """INSERT INTO creem_checkouts
            (id,account_id,request_key,pack,product,price_cents,credits,created_at,mode)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (ref, owner.id, request_id, pack_id, product, price, credits, time.time(), environment),
        )
    try:
        identifier, url = creem.create(config, product, price, ref, settings.site_origin)
        with owner.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            owner.current(c)
            c.execute(
                "UPDATE creem_checkouts SET checkout_id=?,checkout_url=? WHERE id=?",
                (identifier, url, ref),
            )
    except (DomainError, sqlite3.IntegrityError) as err:
        # An unbound checkout has never been exposed to the browser and cannot settle.
        with owner.database.connect() as c:
            c.execute("DELETE FROM creem_checkouts WHERE id=? AND checkout_id IS NULL", (ref,))
        if isinstance(err, sqlite3.IntegrityError):
            raise DomainError(409, "Conflicting checkout reference.") from None
        raise
    return {"checkout_url": url}


def record(database, event, environment="test"):
    session = event["object"]
    with database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if event["eventType"] == "refund.created":
            txn = session["transaction"]
            refunds.record(
                c,
                mode=environment,
                event_id=event["id"],
                refund_id=session["id"],
                order_id=txn.get("order"),
                transaction_id=txn["id"],
                amount=session.get("refund_amount"),
                total=txn.get("amount_paid"),
                currency=txn["currency"],
            )
            return
        _payment(c, session, event["id"], environment)


def _payment(c, session, event_id, environment):
    ref = session["request_id"]
    quote = c.execute(
        """SELECT q.*,a.username GLOB '~closed_*' AS closed,l.needs_lookup
           FROM creem_checkouts q JOIN accounts a ON a.id=q.account_id
           LEFT JOIN creem_creation l ON l.checkout_ref=q.id
           WHERE q.id=? AND q.mode=?""",
        (ref, environment),
    ).fetchone()
    if not quote or (quote["checkout_id"] and quote["checkout_id"] != session["id"]):
        raise DomainError(409, "Unknown checkout.")
    order = creem.paid_order(session, quote)
    previous = c.execute("SELECT * FROM creem_receipts WHERE id=?", (ref,)).fetchone()
    if previous:
        if (
            previous["checkout_id"] != session["id"]
            or previous["order_id"] != order["id"]
            or previous["transaction_id"] != order["transaction"]
            or previous["paid_total"] not in (None, order["amount_paid"])
        ):
            raise DomainError(409, "Checkout already settled.")
        return
    if not quote["checkout_id"] and not quote["needs_lookup"]:
        raise DomainError(409, "Unknown checkout.")
    receipt = (
        order["id"],
        order["transaction"],
        event_id,
        time.time(),
        order["amount_paid"],
        order["currency"],
        ref,
    )
    review = quote["closed"] or not quote["checkout_id"]
    try:
        if review:
            reason = "closed_account" if quote["closed"] else "unbound_checkout"
            c.execute(
                """INSERT INTO creem_payment_review
                   (order_id,transaction_id,event_id,paid_at,paid_total,paid_currency,
                    checkout_ref,checkout_id,reason) VALUES (?,?,?,?,?,?,?,?,?)""",
                (*receipt, session["id"], reason),
            )
            c.execute("DELETE FROM creem_creation WHERE checkout_ref=?", (ref,))
        else:
            c.execute(
                """UPDATE creem_checkouts SET order_id=?,transaction_id=?,event_id=?,
                   paid_at=?,paid_total=?,paid_currency=? WHERE id=?""",
                receipt,
            )
    except sqlite3.IntegrityError:
        raise DomainError(409, "Conflicting receipt.") from None
    if not review:
        turns.purchase(c, quote["account_id"], quote["credits"], ref, mode=environment)
    refunds.apply_pending(
        c, mode=environment, order_id=order["id"], transaction_id=order["transaction"]
    )
