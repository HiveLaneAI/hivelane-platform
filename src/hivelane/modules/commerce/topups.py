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
CREATION_LEASE = 60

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
        """SELECT max(CASE WHEN l.needs_lookup=0 THEN l.lease_until
                           WHEN paid_at IS NULL THEN created_at+? ELSE paid_at+? END)
           FROM creem_checkouts q LEFT JOIN creem_creation l ON l.checkout_ref=q.id
           WHERE account_id=? AND NOT EXISTS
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
    token = str(uuid4())
    with owner.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        owner.current(c)
        now = time.time()
        quote = c.execute(
            """SELECT q.*,r.reason AS review FROM creem_checkouts q
               LEFT JOIN creem_payment_review r ON r.checkout_ref=q.id
               WHERE q.account_id=? AND q.request_key=?""",
            (owner.id, request_id),
        ).fetchone()
        if quote:
            if (
                quote["pack"] != pack_id
                or quote["paid_at"] is not None
                or quote["review"]
                or quote["product"] != product
                or quote["mode"] != environment
                or quote["price_cents"] != price
                or quote["credits"] != credits
            ):
                raise DomainError(409, "This checkout request has already been used.")
            ref, created = quote["id"], quote["created_at"]
            if created + CHECKOUT_WINDOW <= now:
                raise DomainError(409, "Checkout expired. Check your Credits before buying again.")
            if quote["checkout_id"]:
                return {"checkout_url": quote["checkout_url"]}
        else:
            ref, created = str(uuid4()), now
            c.execute(
                """INSERT INTO creem_checkouts
                   (id,account_id,request_key,pack,product,price_cents,credits,created_at,mode)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (ref, owner.id, request_id, pack_id, product, price, credits, now, environment),
            )
            c.execute("INSERT INTO creem_creation(checkout_ref) VALUES(?)", (ref,))
        lease = c.execute(
            """UPDATE creem_creation SET lease_token=?,lease_until=?
               WHERE checkout_ref=? AND lease_until<=? RETURNING needs_lookup""",
            (token, min(created + CHECKOUT_WINDOW, now + CREATION_LEASE), ref, now),
        ).fetchone()
        if not lease:
            raise DomainError(409, "Checkout is being prepared. Retry with the same request ID.")

        if lease["needs_lookup"]:
            # Roll the claim back. Only an independently verified provider ID can resume.
            raise DomainError(409, "Checkout needs reconciliation. Do not start a second payment.")

    try:
        creem.check_product(config, product, price)
        _mark_submission(owner, ref, token)
        identifier, url = creem.create(config, product, price, ref, settings.site_origin)
        _bind(owner, ref, token, identifier, url)
    except (DomainError, sqlite3.IntegrityError) as err:
        # Preserve ambiguous submissions. Never clear another creator's lease.
        with owner.database.connect() as c:
            c.execute(
                """UPDATE creem_creation SET lease_token=NULL,lease_until=0
                   WHERE checkout_ref=? AND lease_token=?""",
                (ref, token),
            )
        if isinstance(err, sqlite3.IntegrityError):
            raise DomainError(409, "Conflicting checkout reference.") from None
        raise
    return {"checkout_url": url}


def recover_pending(database, config, ref, checkout_id):
    """Operator-only recovery of an unresolved submission. No write lock across provider I/O."""

    def eligible(c):
        q = c.execute(
            """SELECT q.account_id, q.pack,q.product,q.price_cents,q.credits,q.created_at
               FROM creem_checkouts q JOIN creem_creation l ON q.id=l.checkout_ref
               JOIN accounts a ON q.account_id=a.id
               WHERE q.id=? AND q.mode=? AND q.checkout_id IS NULL AND q.paid_at IS NULL
                 AND l.needs_lookup=1 AND l.lease_until<=? AND a.username NOT GLOB '~closed_*'
                 AND NOT EXISTS (SELECT 1 FROM creem_payment_review WHERE checkout_ref=q.id)""",
            (ref, config.environment, time.time()),
        ).fetchone()
        if (
            not q
            or not config.enabled
            or q["created_at"] + CHECKOUT_WINDOW <= time.time()
            or PACKS.get(q["pack"]) != (q["price_cents"], q["credits"])
            or getattr(config, q["pack"]) != q["product"]
        ):
            raise _lost_lease()
        return q

    with database.connect() as c:
        quote = eligible(c)
    identifier, url = creem.recover(
        config, quote["product"], quote["price_cents"], ref, checkout_id
    )
    try:
        with database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if eligible(c) != quote:
                raise _lost_lease()
            if not c.execute(
                "UPDATE creem_checkouts SET checkout_id=?,checkout_url=? "
                "WHERE id=? AND checkout_id IS NULL",
                (identifier, url, ref),
            ).rowcount:
                raise _lost_lease()
            if not c.execute("DELETE FROM creem_creation WHERE checkout_ref=?", (ref,)).rowcount:
                raise _lost_lease()
    except sqlite3.IntegrityError:
        raise DomainError(409, "Conflicting checkout reference.") from None


def _lost_lease():
    return DomainError(409, "Checkout state changed. Retry with the same request ID.")


def _mark_submission(owner, ref, token):
    # Commit before the provider POST. From here on any retry may only look up
    # this reference, even if the first process dies before receiving a reply.
    with owner.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        owner.current(c)
        if not c.execute(
            """UPDATE creem_creation SET needs_lookup=1 WHERE checkout_ref=? AND lease_token=?
               AND lease_until>? AND needs_lookup=0""",
            (ref, token, time.time()),
        ).rowcount:
            raise _lost_lease()


def _bind(owner, ref, token, identifier, url):
    with owner.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        owner.current(c)
        if not c.execute(
            """DELETE FROM creem_creation WHERE checkout_ref=? AND lease_token=?
               AND lease_until>? AND needs_lookup=1""",
            (ref, token, time.time()),
        ).rowcount:
            raise _lost_lease()
        if not c.execute(
            """UPDATE creem_checkouts SET checkout_id=?,checkout_url=?
               WHERE id=? AND account_id=? AND checkout_id IS NULL""",
            (identifier, url, ref, owner.id),
        ).rowcount:
            raise _lost_lease()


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
