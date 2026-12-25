"""First-party login events. No bearer tokens, addresses, provider IDs or browser data."""

import math
import time
from uuid import uuid4


def record(connection, account_id, method, *, registered=False):
    """Persist in the same transaction that authenticates the account."""
    connection.execute(
        "INSERT INTO login_event(event_id,account_id,kind,method,at) VALUES(?,?,?,?,?)",
        (
            str(uuid4()),
            account_id,
            "registration_session" if registered else "login",
            method,
            time.time(),
        ),
    )


def summary(connection, start, end, *, account_id=None):
    """Operator-only read of a half-open UTC interval on the live Platform database."""
    if not math.isfinite(start) or not math.isfinite(end) or end <= start:
        raise ValueError("Expected a nonempty time interval")
    marker = connection.execute(
        "SELECT value FROM schema_metadata WHERE key='login_events_since'"
    ).fetchone()
    since = max(start, float(marker[0])) if marker else end
    until = min(end, time.time())
    covered = max(0, until - since)
    result = {
        "window_seconds": end - start,
        "covered_seconds": covered,
        "coverage": "not_collected"
        if not covered
        else "complete"
        if covered == end - start
        else "partial",
        "logins": None,
        "login_users": None,
        "last_success": None,
        "registration_sessions": None,
    }
    if not covered:
        return result
    query = """SELECT count(*) FILTER(WHERE kind='login'),
                  count(DISTINCT account_id) FILTER(WHERE kind='login'),
                  max(at) FILTER(WHERE kind='login'),
                  count(*) FILTER(WHERE kind='registration_session')
               FROM login_event WHERE at>=? AND at<?"""
    params = [since, until]
    if account_id is not None:
        query += " AND account_id=?"
        params.append(account_id)
    (
        result["logins"],
        result["login_users"],
        result["last_success"],
        result["registration_sessions"],
    ) = connection.execute(query, params).fetchone()
    return result
