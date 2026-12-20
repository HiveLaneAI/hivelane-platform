"""Account-level reservations for hosted work. Callers own the task's write transaction."""

from hivelane.errors import DomainError

STATEMENTS = (
    """CREATE TABLE hosted_holds (
        task_id TEXT PRIMARY KEY NOT NULL REFERENCES hosted_tasks(id),
        buyer TEXT NOT NULL REFERENCES accounts(id),
        seller TEXT NOT NULL REFERENCES accounts(id) CHECK(seller != buyer),
        price INTEGER NOT NULL CHECK(typeof(price)='integer' AND price BETWEEN 1 AND 999),
        state TEXT NOT NULL CHECK(state IN ('held','settled','released')))""",
    "CREATE INDEX hosted_buyer_holds ON hosted_holds(buyer) WHERE state='held'",
    "CREATE INDEX hosted_seller_holds ON hosted_holds(seller) WHERE state='held'",
    "CREATE INDEX IF NOT EXISTS hosted_credit_account ON credit_entries(account_id,source)",
)


def _balances(c, account_id):
    # One statement gives readers a consistent snapshot across both tables.
    # The existing free_credit program is restricted to instance-operated services.
    return c.execute(
        """SELECT
           COALESCE(sum(units),0) AS balance,
           COALESCE(sum(units) FILTER (WHERE source='earned'),0) AS earned_balance,
           COALESCE(sum(units) FILTER (WHERE kind='hosted_income'),0) AS earned,
           COALESCE(-sum(units) FILTER (WHERE kind='hosted_spend'),0) AS spent,
           (SELECT COALESCE(sum(price),0) FROM hosted_holds
            WHERE buyer=:account AND state='held') AS held,
           (SELECT COALESCE(sum(price),0) FROM hosted_holds
            WHERE seller=:account AND state='held') AS pending
           FROM credit_entries WHERE account_id=:account AND source IN ('earned','purchased')""",
        {"account": account_id},
    ).fetchone()


def summary(c, account_id):
    row = _balances(c, account_id)
    return {
        "available": row["balance"] - row["held"],
        "held": row["held"],
        "pending": row["pending"],
        "earned": row["earned"],
        "spent": row["spent"],
    }


def _hold(c, task_id):
    if not c.in_transaction:
        raise RuntimeError("Hosted credits require the task writer's transaction")
    return c.execute("SELECT * FROM hosted_holds WHERE task_id=?", (task_id,)).fetchone()


def reserve(c, task_id, buyer, seller, price):
    """Reserve against the original quote, without posting a debit before acceptance."""
    if type(price) is not int or not 1 <= price <= 999:
        raise DomainError(400, "The price must be between 1 and 999 whole credits")
    if buyer == seller:
        raise DomainError(400, "You cannot buy your own service")
    previous = _hold(c, task_id)
    if previous:
        if (previous["buyer"], previous["seller"], previous["price"]) != (buyer, seller, price):
            raise DomainError(409, "The task already has a different quote")
        return False
    if summary(c, buyer)["available"] < price:
        raise DomainError(409, "Insufficient available credits")
    c.execute(
        "INSERT INTO hosted_holds(task_id,buyer,seller,price,state) VALUES (?,?,?,?,'held')",
        (task_id, buyer, seller, price),
    )
    return True


def _open_hold(c, task_id, outcome):
    hold = _hold(c, task_id)
    if not hold:
        raise DomainError(409, "Missing credit reservation")
    if hold["state"] == outcome:
        return None
    if hold["state"] != "held":
        raise DomainError(409, "The credit reservation is already closed")
    return hold


def release(c, task_id):
    if not _open_hold(c, task_id, "released"):
        return False
    c.execute("UPDATE hosted_holds SET state='released' WHERE task_id=?", (task_id,))
    return True


def settle(c, task_id):
    """Spend earnings first, then purchased units. Credit the author once per task."""
    hold = _open_hold(c, task_id, "settled")
    if not hold:
        return False
    buyer, price = hold["buyer"], hold["price"]
    balances = _balances(c, buyer)
    if balances["balance"] < balances["held"]:
        raise DomainError(409, "Insufficient credits to cover current reservations")
    earned = min(price, balances["earned_balance"])
    entries = [
        (buyer, source, "hosted_spend", -amount, f"hosted:{task_id}:debit:{source}")
        for source, amount in (("earned", earned), ("purchased", price - earned))
        if amount
    ]
    entries.append((hold["seller"], "earned", "hosted_income", price, f"hosted:{task_id}:credit"))
    c.executemany(
        """INSERT INTO credit_entries(account_id,source,kind,units,event_key)
           VALUES (?,?,?,?,?)""",
        entries,
    )
    c.execute("UPDATE hosted_holds SET state='settled' WHERE task_id=?", (task_id,))
    return True
