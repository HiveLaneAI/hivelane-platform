"""Signed-in account owners can start a one-time checkout."""

import sqlite3
import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.commerce import creem, refunds, turns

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
        quote = c.execute(
            "SELECT * FROM creem_checkouts WHERE id=? AND checkout_id=? AND mode=?",
            (session["request_id"], session["id"], environment),
        ).fetchone()
        if not quote:
            raise DomainError(409, "Unknown checkout.")
        order = creem.paid_order(session, quote)
        if quote["paid_at"] is not None:
            if (quote["order_id"], quote["transaction_id"]) != (
                order["id"],
                order["transaction"],
            ) or (quote["paid_total"] is not None and quote["paid_total"] != order["amount_paid"]):
                raise DomainError(409, "Checkout already settled.")
            return
        try:
            c.execute(
                """UPDATE creem_checkouts SET order_id=?,transaction_id=?,event_id=?,
                   paid_at=?,paid_total=?,paid_currency=?
                WHERE id=?""",
                (
                    order["id"],
                    order["transaction"],
                    event["id"],
                    time.time(),
                    order["amount_paid"],
                    order["currency"],
                    quote["id"],
                ),
            )
        except sqlite3.IntegrityError:
            raise DomainError(409, "Conflicting receipt.") from None
        turns.purchase(c, quote["account_id"], quote["credits"], quote["id"], mode=environment)
        refunds.apply_pending(
            c, mode=environment, order_id=order["id"], transaction_id=order["transaction"]
        )
