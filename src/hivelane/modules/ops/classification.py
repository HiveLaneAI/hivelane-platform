"""Label owners for reporting. Labels never grant access or affect their balance."""

import time
from typing import Literal

from hivelane.errors import DomainError

Segment = Literal["pending", "external", "internal", "test"]
Status = Literal["all", "open", "closed"]
Reason = Literal["initial", "verified", "correction"]
PAGE_SIZE = 50

# Version zero is implicit for every unclassified account, including historic owners.
# Keep the anonymized account ID after closure for correcting historic reports.
_MEMBERS = """
    SELECT a.id AS account_id,
           CASE WHEN a.username NOT GLOB '~closed_*' THEN a.username END AS username,
           a.username GLOB '~closed_*' AS closed, a.created_at,
           coalesce(l.segment,'pending') AS segment,coalesce(l.version,0) AS version
    FROM accounts a LEFT JOIN classification l
        ON l.account_id=a.id AND l.version=(
            SELECT max(version) FROM classification WHERE account_id=a.id
        )
    WHERE a.id!='hivelane-connection-check' AND a.username NOT GLOB '!*'
"""


def _page(rows, key, offset):
    return {
        key: rows[:PAGE_SIZE],
        "next_offset": offset + PAGE_SIZE if len(rows) > PAGE_SIZE else None,
    }


def members(c, segment, status, offset):
    rows = c.execute(
        f"""SELECT * FROM ({_MEMBERS}) WHERE (:segment IS NULL OR segment=:segment)
             AND (:closed IS NULL OR closed=:closed)
             ORDER BY created_at DESC,account_id LIMIT :limit OFFSET :offset""",
        dict(
            segment=segment,
            closed={"all": None, "closed": 1, "open": 0}[status],
            limit=PAGE_SIZE + 1,
            offset=offset,
        ),
    )
    return _page([{**row, "closed": bool(row["closed"])} for row in rows], "accounts", offset)


def _version(c, account_id):
    row = c.execute(_MEMBERS + " AND a.id=?", (account_id,)).fetchone()
    if row is None:
        raise DomainError(404, "Member account not found.")
    return row["version"]


def history(c, account_id, offset):
    _version(c, account_id)
    rows = c.execute(
        """SELECT version,segment,changed_at,admin_id,batch_id,reason_code FROM classification
            WHERE account_id=? ORDER BY version DESC LIMIT ? OFFSET ?""",
        (account_id, PAGE_SIZE + 1, offset),
    )
    return _page([dict(row) for row in rows], "history", offset)


def apply(c, admin_id, batch_id, reason_code, changes):
    """Called inside the same immediate transaction as session revalidation."""
    expected = {x["account_id"]: (x["version"], x["segment"]) for x in changes}
    if not expected or len(expected) != len(changes):
        raise DomainError(422, "Select each account exactly once.")
    prior = c.execute(
        """SELECT account_id,version,segment,changed_at,admin_id,reason_code
           FROM classification WHERE batch_id=? ORDER BY account_id""",
        (batch_id,),
    ).fetchall()
    updated = [
        {"account_id": uid, "version": v + 1, "segment": segment}
        for uid, (v, segment) in sorted(expected.items())
    ]
    if prior:
        original = [dict(row) for row in prior]
        changed_at = original[0]["changed_at"]
        if original != [
            dict(row, admin_id=admin_id, reason_code=reason_code, changed_at=changed_at)
            for row in updated
        ]:
            raise DomainError(409, "Batch identifier already used for a different decision.")
    else:
        for uid, (v, _) in expected.items():
            if _version(c, uid) != v:
                raise DomainError(409, "Classification changed. Reload before continuing.")
        changed_at = time.time()
        c.executemany(
            """INSERT INTO classification
               (account_id,version,segment,changed_at,admin_id,batch_id,reason_code)
               VALUES(:account_id,:version,:segment,:changed_at,:admin_id,:batch_id,:reason_code)""",
            [
                dict(
                    row,
                    admin_id=admin_id,
                    reason_code=reason_code,
                    changed_at=changed_at,
                    batch_id=batch_id,
                )
                for row in updated
            ],
        )
    return dict(
        operator_id=admin_id,
        batch_id=batch_id,
        reason_code=reason_code,
        changed_at=changed_at,
        changes=updated,
    )
