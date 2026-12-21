"""One subscription per owner and Paddle environment. No Agent may purchase or manage it."""

import secrets
import time
from datetime import UTC, datetime

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.commerce import billing_events, paddle


def now():
    return time.time()


def _latest(c, account, environment):
    return c.execute(
        """SELECT * FROM billing_checkouts WHERE account_id=? AND environment=?
              ORDER BY created DESC,rowid DESC LIMIT 1""",
        (account, environment),
    ).fetchone()


def _state(c, row):
    if row and row["subscription"]:
        return billing_events.snapshot(c, row, now())
    return dict(
        status="pending" if row else "free", pro=False, until=None, cancel_at_period_end=False
    )


def _can_restart(state):
    return state["status"] == "canceled" and not state["pro"]


def check_closure(c, account, environment):
    # Never silently strand an auto-renewing customer after account deletion.
    for env in {"production", environment}:
        row = _latest(c, account, env)
        if row and not row["subscription"]:
            if row["txn"] or row["created"] > now() - 120:
                raise DomainError(409, "Discard the pending checkout in Billing first.")
        if row and row["subscription"]:
            state = _state(c, row)
            if state["status"] != "canceled" and not state["cancel_at_period_end"]:
                raise DomainError(
                    409, "Cancel recurring billing in Settings before closing your account."
                )


def _read(owner, config):
    with owner.database.connect() as c:
        c.execute("BEGIN")
        owner.current(c)
        row = _latest(c, owner.id, config.environment)
        return row, _state(c, row)


def overview(owner, config):
    row, state = _read(owner, config)
    until = state.pop("until")
    return dict(
        **state,
        enabled=config.enabled,
        environment=config.environment,
        client_token=config.client_token if config.enabled else None,
        plans=[
            dict(interval="monthly", amount_usd=config.monthly_usd),
            dict(interval="yearly", amount_usd=config.yearly_usd),
        ],
        interval=row["plan"] if row else None,
        paid_until=datetime.fromtimestamp(until, UTC).isoformat() if until else None,
        can_manage=bool(row and row["subscription"] and config.portal_id),
    )


def portal(owner, config):
    if not overview(owner, config)["can_manage"]:
        raise DomainError(409, "No subscription to manage.")
    # Let Paddle verify the billing email. A checkout email alone does not prove
    # the current user should be able to manage every purchase by this customer.
    host = "sandbox-customer-portal" if config.environment == "sandbox" else "customer-portal"
    return {"url": f"https://{host}.paddle.com/{config.portal_id}"}


def _draft(c, owner, config):
    owner.current(c)
    row = _latest(c, owner.id, config.environment)
    if not row:
        return None
    if row["subscription"]:
        if not _can_restart(_state(c, row)):
            raise DomainError(409, "Manage your existing subscription instead.")
        return None
    if not row["txn"]:
        if row["created"] > now() - 120:
            raise DomainError(409, "A checkout is being prepared. Try again shortly.")
        c.execute("DELETE FROM billing_checkouts WHERE id=?", (row["id"],))
        return None
    return row


def _cancel(owner, config, row):
    paddle.cancel_transaction(
        environment=config.environment, api_key=config.api_key, transaction_id=row["txn"]
    )
    with owner.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM billing_checkouts WHERE id=? AND subscription IS NULL", (row["id"],))


def checkout(owner, config, plan):
    if not config.api_key or (plan and not config.enabled):
        raise DomainError(503, "Checkout is unavailable.")
    rate_limit(owner.database, "billing:" + owner.id, 12, 300)
    price = config.monthly if plan == "monthly" else config.yearly
    ref = secrets.token_urlsafe(32)
    # Reserve a single draft before contacting Paddle. Never hold a SQLite
    # writer lock across a network call or replace a still-payable transaction.
    with owner.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        row = _draft(c, owner, config)
        if row and plan and row["price_id"] == price:
            return {"transaction_id": row["txn"]}
    if row:
        _cancel(owner, config, row)
    if not plan:
        return {"discarded": True}
    with owner.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if _draft(c, owner, config):
            raise DomainError(409, "A checkout is already open. Refresh billing.")
        c.execute(
            """INSERT INTO billing_checkouts(id,account_id,environment,plan,price_id,created)
                     VALUES (?,?,?,?,?,?)""",
            (ref, owner.id, config.environment, plan, price, now()),
        )
    try:
        txn = paddle.create_transaction(
            environment=config.environment,
            api_key=config.api_key,
            price_id=price,
            checkout_id=ref,
            interval=plan,
            amount_usd=config.monthly_usd if plan == "monthly" else config.yearly_usd,
        )
        with owner.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            owner.current(c)
            if not c.execute("UPDATE billing_checkouts SET txn=? WHERE id=?", (txn, ref)).rowcount:
                raise DomainError(409, "Checkout expired. Refresh billing.")
    except Exception:
        with owner.database.connect() as c:
            c.execute("DELETE FROM billing_checkouts WHERE id=? AND txn IS NULL", (ref,))
        raise
    return {"transaction_id": txn}


def report(owner, config):
    with owner.database.connect() as c:
        c.execute("BEGIN")
        owner.current(c)
        if not _state(c, _latest(c, owner.id, config.environment))["pro"]:
            raise DomainError(403, "An active Pro subscription is required.")
        rows = c.execute(
            """WITH RECURSIVE months(first,n) AS (
             SELECT date(?,'unixepoch','start of month'),1
             UNION ALL SELECT date(first,'-1 month'),n+1 FROM months WHERE n<12
          ), activity AS (
             SELECT strftime('%Y-%m',posted_at,'unixepoch') month,
                  sum(CASE WHEN kind='income' THEN hundredths ELSE 0 END) earned,
                  sum(CASE WHEN kind='spend' THEN -hundredths ELSE 0 END) spent
             FROM credit_postings WHERE account_id=? AND kind IN ('income','spend')
                AND posted_at>=unixepoch((SELECT min(first) FROM months)) GROUP BY month)
          SELECT substr(first,1,7) month,coalesce(earned,0)/100.0 earned,
                 coalesce(spent,0)/100.0 spent FROM months
          LEFT JOIN activity ON month=substr(first,1,7) ORDER BY n""",
            (now(), owner.id),
        )
        return {"months": [dict(row) for row in rows]}
