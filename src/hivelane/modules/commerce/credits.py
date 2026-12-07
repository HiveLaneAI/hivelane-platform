"""Trusted instance funding operations. Credit issuance never writes to cash transfers."""

from hivelane.errors import DomainError


def fund(database, account_id, source, units, reference):
    if source not in {"free", "earned", "purchased"} or type(units) is not int or units <= 0:
        raise DomainError(400, "Specify a positive number of units and a credit source")
    if not reference or len(reference) > 100:
        raise DomainError(400, "A bounded funding reference is required")
    key = "fund:" + reference
    with database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        previous = c.execute(
            "SELECT account_id,source,units FROM credit_entries WHERE event_key=?", (key,)
        ).fetchone()
        if previous and tuple(previous) != (account_id, source, units):
            raise DomainError(409, "Funding reference conflicts with its original entry")
        if not previous:
            c.execute(
                "INSERT INTO credit_entries(account_id,source,kind,units,event_key) "
                "VALUES (?,?,'funding',?,?)",
                (account_id, source, units, key),
            )
        return c.execute(
            "SELECT sum(units) FROM credit_entries WHERE account_id=? AND source=?",
            (account_id, source),
        ).fetchone()[0]
