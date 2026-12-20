"""Account-level task transitions and receipts, in the caller's writer transaction."""

import hashlib
import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.modules.commerce import hosted_credits

TASKS = """SELECT t.*, a.username AS buyer_name, b.username AS seller_name
           FROM hosted_tasks t JOIN accounts a ON a.id=t.buyer JOIN accounts b ON b.id=t.seller"""
ACTIONS = {
    "approve": ("seller", {"requested"}, "accepted"),
    "decline": ("seller", {"requested"}, "declined"),
    "cancel": ("buyer", {"requested", "accepted", "needs_input"}, "cancelled"),
    "reply": ("buyer", {"needs_input"}, "accepted"),
    "revise": ("buyer", {"delivered"}, "accepted"),
    "accept": ("buyer", {"delivered"}, "completed"),
}


def notify(c, *owners):
    c.executemany(
        """INSERT INTO hosted_updates VALUES(?,1)
        ON CONFLICT(account_id) DO UPDATE SET revision=revision+1""",
        [(owner,) for owner in owners],
    )


def message(c, job, role, text, kind=None):
    c.execute(
        "INSERT INTO hosted_messages(task_id,role,body,created_at,kind) VALUES(?,?,?,?,?)",
        (job, role, text, time.time(), kind),
    )


def quote(row):
    return hashlib.sha256(f"{row['id']}:{row['updated_at']}".encode()).hexdigest()


def listing(row):
    result = dict(row)
    result.pop("updated_at")
    return {**result, "quote": quote(row)}


def item(row, owner):
    side = "buy" if row["buyer"] == owner else "sell"
    peer = row["seller_name" if side == "buy" else "buyer_name"]
    return {
        **{k: row[k] for k in ("id", "service_id", "title", "price", "status", "updated_at")},
        "account_id": owner,
        "version": row["version"],
        "side": side,
        "peer": "Closed account" if peer.startswith("~") else peer,
        "can_cancel": side == "buy"
        and not row["delivered_once"]
        and row["status"] in ACTIONS["cancel"][1],
    }


def lookup(c, owner, job):
    row = c.execute(TASKS + " WHERE t.id=? AND ? IN (t.buyer,t.seller)", (job, owner)).fetchone()
    if not row:
        raise DomainError(404, "Task not found")
    return row


def detail(c, owner, job):
    result = item(lookup(c, owner, job), owner)
    result["messages"] = [
        dict(m)
        for m in c.execute(
            "SELECT role,body,created_at FROM hosted_messages WHERE task_id=? ORDER BY id", (job,)
        )
    ]
    return result


def create(c, owner, data):
    service = c.execute(
        "SELECT * FROM hosted_skills WHERE id=? AND status='published'", (data.service_id,)
    ).fetchone()
    if not service:
        raise DomainError(409, "This service is no longer available")
    if service["owner"] == owner:
        raise DomainError(409, "You cannot request your own service")
    if service["price"] != data.price or quote(service) != data.quote:
        raise DomainError(409, "The service changed. Review the latest details and price.")
    job = str(uuid4())
    now = time.time()
    c.execute(
        """INSERT INTO hosted_tasks(id,service_id,buyer,seller,title,price,
        created_at,updated_at,status)
        VALUES(?,?,?,?,?,?,?,?,'requested')""",
        (job, data.service_id, owner, service["owner"], service["title"], data.price, now, now),
    )
    hosted_credits.reserve(c, job, owner, service["owner"], data.price)
    message(c, job, "buyer", data.body)
    notify(c, owner, service["owner"])
    return job


def transition(c, owner, job, data, enabled):
    row = lookup(c, owner, job)
    role, allowed, status = ACTIONS[data.action]
    if row[role] != owner:
        raise DomainError(403, "Only the " + role + " can do that")
    if data.version != row["version"]:
        raise DomainError(409, "The task changed. Review the latest messages.")
    if row["status"] not in allowed or (data.action == "cancel" and row["delivered_once"]):
        raise DomainError(409, "This action is no longer available")
    if status == "accepted" and not enabled:
        raise DomainError(503, "Hosted work is disabled")
    if data.action in ("reply", "revise"):
        if not data.body:
            raise DomainError(422, "Write a message first")
        message(c, job, "buyer", data.body)
    elif data.body:
        raise DomainError(422, "Unexpected message for this action")
    if status in ("declined", "cancelled"):
        hosted_credits.release(c, job)
    elif status == "completed":
        hosted_credits.settle(c, job)
    c.execute(
        "UPDATE hosted_tasks SET version=version+1,status=?,updated_at=?,lease=NULL WHERE id=?",
        (status, time.time(), job),
    )
    notify(c, row["buyer"], row["seller"])


def command(c, owner, job, data, enabled):
    # A retry after a lost response returns the current task without another hold or run.
    digest = hashlib.sha256(((job or "") + "\n" + data.model_dump_json()).encode()).hexdigest()
    existing = c.execute(
        "SELECT * FROM hosted_commands WHERE account_id=? AND client_key=?",
        (owner, data.client_key),
    ).fetchone()
    if existing:
        if existing["digest"] != digest:
            raise DomainError(409, "This request identifier has already been used")
        return detail(c, owner, existing["task_id"])
    if job is None:
        if not enabled:
            raise DomainError(503, "Hosted work is disabled")
        job = create(c, owner, data)
    else:
        transition(c, owner, job, data, enabled)
    c.execute("INSERT INTO hosted_commands VALUES(?,?,?,?)", (owner, data.client_key, digest, job))
    return detail(c, owner, job)
