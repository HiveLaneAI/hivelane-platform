"""Persist signed billing facts. Delivery order has no effect on paid periods."""

import re
from datetime import datetime

from hivelane.errors import DomainError

SUBSCRIPTIONS = {
    "subscription.created",
    "subscription.updated",
    "subscription.activated",
    "subscription.resumed",
    "subscription.canceled",
    "subscription.paused",
    "subscription.past_due",
}
TRANSACTIONS = {"transaction.completed", "transaction.payment_failed", "transaction.past_due"}
ADJUSTMENTS = {"adjustment.created", "adjustment.updated"}


def _timestamp(value):
    parsed = datetime.fromisoformat(value)
    if not parsed.tzinfo:
        raise ValueError
    return parsed.timestamp()


def _id(prefix, value):
    if not re.fullmatch(prefix + r"_[a-z0-9]{26}", value):
        raise ValueError
    return value


def _parse(event):
    kind = event["event_type"]
    if kind not in SUBSCRIPTIONS | TRANSACTIONS | ADJUSTMENTS | {"transaction.canceled"}:
        return None
    d = event["data"]
    fact = dict(
        kind=kind,
        event_id=_id("evt", event["event_id"]),
        occurred=_timestamp(event["occurred_at"]),
        subscription=None,
        customer=None,
        txn=None,
        price_id=None,
        status=None,
        cancel_pending=None,
        starts=None,
        ends=None,
    )
    if kind == "transaction.canceled":
        fact["txn"] = _id("txn", d["id"])
        return fact if d["status"] == "canceled" else None
    if kind in ADJUSTMENTS:
        if (
            d["status"] == "approved"
            and d["type"] == "full"
            and d["action"] in ("refund", "chargeback", "chargeback_reverse")
        ):
            fact["status"] = d["action"]
            fact["txn"] = _id("txn", d["transaction_id"])
            return fact
        return None

    if kind in TRANSACTIONS:
        if not d.get("subscription_id") or d.get("origin") not in (
            "web",
            "api",
            "subscription_recurring",
        ):
            return None
        fact.update(subscription=_id("sub", d["subscription_id"]), txn=_id("txn", d["id"]))
        if kind == "transaction.completed":
            if d["status"] != "completed" or int(d["details"]["totals"]["grand_total"]) <= 0:
                return None
            fact["status"] = "renewed" if d["origin"] == "subscription_recurring" else "paid"
            period = d.get("billing_period")
            if not period:
                lines = d["details"].get("line_items", [])
                period = lines[0].get("billing_period") if len(lines) == 1 else None
            if period:
                fact.update(
                    starts=_timestamp(period["starts_at"]), ends=_timestamp(period["ends_at"])
                )
            elif fact["status"] == "renewed":
                raise ValueError
        else:
            fact["status"] = "past_due"
    else:
        if d["status"] not in ("active", "canceled", "paused", "past_due", "trialing"):
            raise ValueError
        fact.update(
            subscription=_id("sub", d["id"]),
            status=d["status"],
            cancel_pending=int((d.get("scheduled_change") or {}).get("action") == "cancel"),
        )
        if kind == "subscription.created":
            fact["txn"] = _id("txn", d["transaction_id"])
            if period := d.get("current_billing_period"):
                fact.update(
                    starts=_timestamp(period["starts_at"]), ends=_timestamp(period["ends_at"])
                )
    if fact["ends"] is not None and fact["starts"] >= fact["ends"]:
        raise ValueError
    if len(d["items"]) != 1 or d["items"][0]["quantity"] != 1:
        return None
    item = d["items"][0]
    fact["price_id"] = _id("pri", (item.get("price") or {}).get("id") or item.get("price_id"))
    fact["customer"] = _id("ctm", d["customer_id"])
    return fact


def record(database, config, event):
    try:
        fact = _parse(event)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError):
        raise DomainError(400, "Malformed billing event") from None
    if not fact:
        return
    fact["environment"] = config.environment
    with database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        # A renewal can arrive before the first transaction. Keep only relevant product
        # events, and anonymous refund tombstones keyed by the original transaction.
        if fact["price_id"] and fact["price_id"] not in (config.monthly, config.yearly):
            if not c.execute(
                """SELECT 1 FROM billing_checkouts WHERE environment=:environment
                         AND ((txn=:txn AND price_id=:price_id) OR subscription=:subscription)""",
                fact,
            ).fetchone():
                return
        if not c.execute(
            """INSERT INTO billing_events
                VALUES(:environment,:event_id,:occurred,:kind,:subscription,:customer,:txn,
                       :price_id,:status,:cancel_pending,:starts,:ends)
                ON CONFLICT(environment,event_id) DO NOTHING""",
            fact,
        ).rowcount:
            return
        if fact["kind"] == "transaction.canceled":
            c.execute(
                """DELETE FROM billing_checkouts WHERE environment=:environment
                         AND txn=:txn AND subscription IS NULL""",
                fact,
            )
        # custom_data is editable by a client. Only the transaction ID returned directly
        # by Paddle to this server may attach a subscription to an account.
        if fact["kind"] == "subscription.created" or fact["status"] == "paid":
            c.execute(
                """UPDATE billing_checkouts SET subscription=:subscription,customer=:customer
                  WHERE environment=:environment AND txn=:txn AND price_id=:price_id
                  AND subscription IS NULL""",
                fact,
            )


def snapshot(c, checkout, at):
    """The paid interval and provider lifecycle are independent clocks."""
    events = c.execute(
        """SELECT * FROM billing_events WHERE environment=:environment
           AND subscription=:subscription AND customer=:customer
           AND (price_id=:price_id OR kind IN ('subscription.canceled','subscription.paused')
               OR cancel_pending=1)
           AND (kind!='transaction.completed' OR status='renewed' OR txn=:txn)
           AND (kind!='subscription.created' OR txn=:txn)
           ORDER BY occurred DESC,event_id DESC""",
        dict(checkout),
    ).fetchall()
    change = next((e for e in events if e["kind"] in SUBSCRIPTIONS), None)
    created = next((e for e in events if e["kind"] == "subscription.created"), None)
    refunded = set()
    chargebacks = {}
    for adjustment in c.execute(
        """SELECT txn,status FROM billing_events WHERE environment=:environment
            AND kind IN ('adjustment.created','adjustment.updated')
            AND txn IN (SELECT txn FROM billing_events WHERE environment=:environment
                        AND subscription=:subscription)
            ORDER BY occurred,event_id""",
        dict(checkout),
    ):
        if adjustment["status"] == "refund":
            refunded.add(adjustment["txn"])
        else:
            chargebacks[adjustment["txn"]] = adjustment["status"] == "chargeback"
    refunded.update(txn for txn, disputed in chargebacks.items() if disputed)
    periods = []
    for e in events:
        if e["kind"] != "transaction.completed" or e["txn"] in refunded:
            continue
        period = e if e["ends"] else created
        if period and period["starts"] is not None and period["ends"] is not None:
            periods.append((period["starts"], period["ends"]))
    # A future renewal extends the current interval only if coverage is contiguous.
    until = None
    for start, end in sorted(periods):
        if start <= max(at, until or 0):
            until = max(until or 0, end)
    pro = bool(until and until > at)
    status = "active" if pro else "pending"
    if change and change["status"] in ("canceled", "paused"):
        status = change["status"]
    elif events and events[0]["status"] == "past_due":
        status = "past_due"
    elif not pro and (periods or refunded):
        status = "free"
    return dict(
        status=status,
        pro=pro,
        until=until,
        cancel_at_period_end=bool(change and change["cancel_pending"]),
    )
