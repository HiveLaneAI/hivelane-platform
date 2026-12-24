"""Buyer-approved ceilings for one hosted order. The credit ledger is authoritative."""

import json

from hivelane.errors import DomainError
from hivelane.modules.commerce import turns
from hivelane.security import token_digest

DEFAULT_LIMIT = 3
QUESTION_LIMIT = 3
OPEN = {"requested", "accepted", "needs_input", "delivered"}


def suggestion():
    # Only sent to an authenticated browser. The API never supplies consent by default.
    return dict(
        limit=DEFAULT_LIMIT,
        spent=0,
        held=0,
        remaining=DEFAULT_LIMIT,
        automatic=True,
        version=0,
        paused_reason=None,
    )


def terms(hosted, task):
    kind = "kiro" if task["worker_id"] else "local"
    return token_digest(
        json.dumps(
            [
                task["service_id"],
                task["seller"],
                task["worker_id"],
                task["price"],
                kind,
                hosted.labels if kind == hosted.runtime else None,
            ],
            sort_keys=True,
        )
    )


def question_limit(c, job, after):
    # Only count consecutive clarification requests since the buyer last sent a
    # message in person. Delivery or a manual reply resets the loop guard.
    recent = c.execute(
        """SELECT kind FROM hosted_messages WHERE task_id=? AND role='worker'
           AND id>? ORDER BY id DESC LIMIT ?""",
        (job, after, QUESTION_LIMIT),
    ).fetchall()
    return len(recent) == QUESTION_LIMIT and all(r[0] == "question" for r in recent)


def view(hosted, c, owner, job):
    row = c.execute(
        """SELECT t.*,b.ceiling,b.revision,b.automatic,b.confirmed_message,b.terms,
           g.revoked_at,a.active FROM hosted_budgets b
           JOIN hosted_tasks t ON t.id=b.task_id
           JOIN hosted_requests r ON r.id=b.request_id AND r.task_id=t.id
           JOIN oauth_grants g ON g.id=r.grant_id AND g.account_id=t.buyer
           JOIN agents a ON a.id=g.agent_id
           WHERE b.task_id=? AND t.buyer=?""",
        (job, owner),
    ).fetchone()
    if not row:
        return None
    bill = turns.billing(c, "skill", job)
    remaining = row["ceiling"] - bill["spent"] - bill["held"]
    revoked = row["revoked_at"] is not None or not row["active"]
    reason = None
    if row["status"] not in OPEN:
        reason = "closed"
    elif revoked:
        reason = "revoked"
    elif remaining <= 0:
        reason = "limit_reached"
    elif not row["automatic"]:
        reason = "disabled"
    elif row["terms"] != terms(hosted, row):
        reason = "terms_changed"
    elif (
        row["status"] == "delivered"
        and c.execute(
            """SELECT role FROM hosted_messages WHERE task_id=? AND role!='system'
           ORDER BY id DESC LIMIT 1""",
            (job,),
        ).fetchone()[0]
        == "buyer"
    ):
        # A failed revision reopens the previous delivery, with a system notice
        # but no Worker response. Do not let that notice launch a retry loop.
        reason = "revision_failed"
    elif question_limit(c, job, row["confirmed_message"]):
        reason = "question_limit"
    elif not bill["held"] and turns.summary(c, owner)["available"] < 1:
        reason = "insufficient_balance"
    return dict(
        limit=row["ceiling"],
        spent=bill["spent"],
        held=bill["held"],
        remaining=remaining,
        automatic=bool(row["automatic"]) and not revoked,
        version=row["revision"],
        paused_reason=reason,
    )


def create(hosted, c, owner, job, request_id, data):
    if data.version != 0:
        raise DomainError(409, "Reload the original order before confirming.")
    task = c.execute("SELECT * FROM hosted_tasks WHERE id=? AND buyer=?", (job, owner)).fetchone()
    c.execute(
        """INSERT INTO hosted_budgets(task_id,request_id,ceiling,automatic,revision,terms)
           VALUES(?,?,?,?,1,?)""",
        (job, request_id, data.limit, data.automatic, terms(hosted, task)),
    )


def change(hosted, c, owner, job, data):
    current = view(hosted, c, owner, job)
    if current is None:
        raise DomainError(404, "Task budget not found")
    if current["paused_reason"] == "closed":
        raise DomainError(409, "This task has closed.")
    if current["version"] != data.version:
        raise DomainError(409, "The budget changed. Reload before continuing.")
    if current["paused_reason"] == "revoked" and data.automatic:
        raise DomainError(409, "The connection is no longer active.")
    if data.limit < current["spent"] + current["held"]:
        raise DomainError(409, "The limit must cover credits already spent or reserved.")
    c.execute(
        """UPDATE hosted_budgets SET ceiling=?,automatic=?,revision=revision+1
           WHERE task_id=?""",
        (data.limit, data.automatic, job),
    )


def before_message(c, job, *, automated):
    # Runs in the same BEGIN IMMEDIATE transaction as the message and its hold,
    # including direct buyer replies from the Web.
    row = c.execute("SELECT ceiling FROM hosted_budgets WHERE task_id=?", (job,)).fetchone()
    if row is None:
        if automated:
            raise DomainError(409, "No automatic budget for this task.")
        return
    billing = turns.billing(c, "skill", job)
    if billing["spent"] + billing["held"] >= row[0]:
        raise DomainError(409, "Increase this task’s budget before sending another message.")
    if not automated:
        c.execute(
            """UPDATE hosted_budgets SET confirmed_message=(
               SELECT coalesce(max(id),0) FROM hosted_messages WHERE task_id=?
               ) WHERE task_id=?""",
            (job, job),
        )
