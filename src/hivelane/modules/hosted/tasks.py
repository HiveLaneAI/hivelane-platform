"""Account-level task transitions and receipts, in the caller's writer transaction."""

import hashlib
import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.modules.commerce import hosted_credits, turns
from hivelane.modules.hosted import access, budgets

TASKS = """SELECT t.*, EXISTS(SELECT 1 FROM hosted_holds h WHERE h.task_id=t.id) AS legacy,
           a.username AS buyer_name, b.username AS seller_name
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
    # Status triggers can queue an approval, a question, a delivery or a final notice.
    c.hosted_update = True
    c.executemany(
        """INSERT INTO hosted_updates VALUES(?,1)
        ON CONFLICT(account_id) DO UPDATE SET revision=revision+1""",
        [(owner,) for owner in owners],
    )


def message(c, job, role, text, kind=None):
    return c.execute(
        "INSERT INTO hosted_messages(task_id,role,body,created_at,kind) VALUES(?,?,?,?,?)",
        (job, role, text, time.time(), kind),
    ).lastrowid


def legacy(c, job):
    return bool(c.execute("SELECT 1 FROM hosted_holds WHERE task_id=?", (job,)).fetchone())


def buyer_message(c, job, buyer, seller, title, body):
    mid = message(c, job, "buyer", body)
    if not legacy(c, job):
        turns.reserve(c, f"skill:{job}:{mid}", buyer, seller, "skill", job, title)


def quote(row):
    return hashlib.sha256(f"{row['id']}:{row['updated_at']}".encode()).hexdigest()


def listing(row):
    result = dict(row)
    result.pop("updated_at")
    result.pop("worker_id", None)
    return {**result, "quote": quote(row)}


def page(c, owner, limit=-1, offset=0):
    rows = c.execute(
        TASKS
        + """ WHERE t.buyer=? OR t.seller=? ORDER BY t.updated_at DESC,t.id LIMIT ? OFFSET ?""",
        (owner, owner, limit, offset),
    ).fetchall()
    bills = turns.skill_bills(c, [r["id"] for r in rows if not r["legacy"]])
    return [item(c, row, owner, bills=bills) for row in rows]


def item(c, row, owner, *, bills=None):
    side = "buy" if row["buyer"] == owner else "sell"
    peer = row["seller_name" if side == "buy" else "buyer_name"]
    if bills is None:
        bill = None if row["legacy"] else turns.billing(c, "skill", row["id"])
    else:
        bill = bills.get(row["id"])
    return {
        **{k: row[k] for k in ("id", "service_id", "title", "price", "status", "updated_at")},
        **({"billing": bill} if bill is not None else {}),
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
    result = item(c, lookup(c, owner, job), owner)
    result["messages"] = [
        dict(m)
        for m in c.execute(
            "SELECT role,body,created_at FROM hosted_messages WHERE task_id=? ORDER BY id", (job,)
        )
    ]
    return result


def configured(runtimes, row):
    return runtimes["kiro" if row["worker_id"] else "local"]


def available(row, ready):
    return ready is None or row["worker_id"] is None or ready.get(row["id"]) == row["worker_id"]


def offering(c, owner, data, runtimes):
    service = access.permits_request(c, data.service_id, owner)
    if not service or not configured(runtimes, service):
        raise DomainError(409, "This service is no longer available")
    if service["owner"] == owner:
        raise DomainError(409, "You cannot request your own service")
    if service["price"] != data.price or quote(service) != data.quote:
        raise DomainError(409, "The service changed. Review the latest details and price.")
    return service


def create(c, owner, data, runtimes, ready):
    service = offering(c, owner, data, runtimes)
    if not available(service, ready):
        raise DomainError(409, "This service is no longer available")
    job = str(uuid4())
    now = time.time()
    c.execute(
        """INSERT INTO hosted_tasks(id,service_id,buyer,seller,title,price,
        created_at,updated_at,status,worker_id)
        VALUES(?,?,?,?,?,?,?,?,'requested',?)""",
        (
            job,
            data.service_id,
            owner,
            service["owner"],
            service["title"],
            data.price,
            now,
            now,
            service["worker_id"],
        ),
    )
    buyer_message(c, job, owner, service["owner"], service["title"], data.body)
    notify(c, owner, service["owner"])
    return job


def validate_action(c, owner, job, data):
    row = lookup(c, owner, job)
    role, allowed, status = ACTIONS[data.action]
    if row[role] != owner:
        raise DomainError(403, "Only the " + role + " can do that")
    if data.version != row["version"]:
        raise DomainError(409, "The task changed. Review the latest messages.")
    if row["status"] not in allowed or (data.action == "cancel" and row["delivered_once"]):
        raise DomainError(409, "This action is no longer available")
    return row, status


def transition(c, owner, job, data, runtimes, *, automated=False):
    row, status = validate_action(c, owner, job, data)
    if data.action == "approve" and not access.permits_request(
        c, row["service_id"], row["buyer"], pending=True
    ):
        # Commit the rejection and release with this command's receipt. Never
        # dispatch an unauthorized pending job or reopen an already accepted one.
        status = "declined"
    if status == "accepted" and not configured(runtimes, row):
        raise DomainError(503, "Hosted work is disabled")
    if data.action in ("reply", "revise"):
        if not data.body:
            raise DomainError(422, "Write a message first")
        budgets.before_message(c, job, automated=automated)
        buyer_message(c, job, row["buyer"], row["seller"], row["title"], data.body)
    elif data.body:
        raise DomainError(422, "Unexpected message for this action")
    if status in ("declined", "cancelled"):
        if legacy(c, job):
            hosted_credits.release(c, job)
        else:
            turns.release_thread(c, "skill", job)
    elif status == "completed" and legacy(c, job):
        hosted_credits.settle(c, job)
    c.execute(
        "UPDATE hosted_tasks SET version=version+1,status=?,updated_at=?,lease=NULL WHERE id=?",
        (status, time.time(), job),
    )
    c.execute("DELETE FROM hosted_busy WHERE task_id=?", (job,))
    notify(c, row["buyer"], row["seller"])


def receipt(c, owner, data):
    return c.execute(
        "SELECT * FROM hosted_commands WHERE account_id=? AND client_key=?",
        (owner, data.client_key),
    ).fetchone()


def command(c, owner, job, data, runtimes, *, ready=None, automated=False):
    # A retry after a lost response returns the current task without another hold or run.
    digest = hashlib.sha256(((job or "") + "\n" + data.model_dump_json()).encode()).hexdigest()
    existing = receipt(c, owner, data)
    if existing:
        if existing["digest"] != digest:
            raise DomainError(409, "This request identifier has already been used")
        return detail(c, owner, existing["task_id"])
    if job is None:
        if not any(runtimes.values()):
            raise DomainError(503, "Hosted work is disabled")
        job = create(c, owner, data, runtimes, ready)
    else:
        transition(c, owner, job, data, runtimes, automated=automated)
    c.execute("INSERT INTO hosted_commands VALUES(?,?,?,?)", (owner, data.client_key, digest, job))
    return detail(c, owner, job)
