"""Signed-in account owners can start a one-time test checkout on a local instance."""

import sqlite3
import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.commerce import creem, turns

PACKS = {
    "starter": (1000, 100),
    "standard": (2500, 275),
    "plus": (5000, 600),
}


def overview(config):
    return dict(
        provider="creem",
        enabled=config.test_enabled,
        environment="test" if config.test_enabled else "disabled",
        packs=[
            dict(id=key, price_cents=price, credits=credits, currency="USD")
            for key, (price, credits) in PACKS.items()
        ],
    )


def checkout(owner, settings, pack_id, request_id):
    config = settings.creem
    if not config.test_enabled:
        raise DomainError(503, "Credit checkout is unavailable.")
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
            if prior["pack"] != pack_id or prior["paid_at"] is not None:
                raise DomainError(409, "This checkout request has already been used.")
            if not prior["checkout_id"]:
                raise DomainError(409, "The test checkout is being prepared.")
            return {"checkout_url": prior["checkout_url"]}
        c.execute(
            """INSERT INTO creem_checkouts
            (id,account_id,request_key,pack,product,price_cents,credits,created_at)
            VALUES (?,?,?,?,?,?,?,?)""",
            (ref, owner.id, request_id, pack_id, product, price, credits, time.time()),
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


def record(database, event):
    session = event["object"]
    with database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        quote = c.execute(
            "SELECT * FROM creem_checkouts WHERE id=? AND checkout_id=?",
            (session["request_id"], session["id"]),
        ).fetchone()
        if not quote:
            raise DomainError(409, "Unknown test checkout.")
        order = creem.paid_order(session, quote)
        if quote["paid_at"] is not None:
            if (quote["order_id"], quote["transaction_id"]) != (order["id"], order["transaction"]):
                raise DomainError(409, "Checkout already settled.")
            return
        try:
            c.execute(
                """UPDATE creem_checkouts SET order_id=?,transaction_id=?,event_id=?,paid_at=?
                WHERE id=?""",
                (order["id"], order["transaction"], event["id"], time.time(), quote["id"]),
            )
        except sqlite3.IntegrityError:
            raise DomainError(409, "Conflicting receipt.") from None
        turns.purchase(c, quote["account_id"], quote["credits"], quote["id"])
