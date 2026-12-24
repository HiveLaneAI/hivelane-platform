"""The owner approves each order. Only an explicit task budget can delegate later messages."""

import json
import time
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4

from cryptography.fernet import InvalidToken

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.authorization.oauth import OAuthStore
from hivelane.modules.hosted import budgets, events, reviews, tasks
from hivelane.modules.hosted.commands import Brief, Message
from hivelane.security import token_digest

LIFETIME = 15 * 60
SCOPES = ("hivelane:discover", "hivelane:messages")


@dataclass(frozen=True)
class Buyer:
    account_id: str
    agent_id: str
    grant_id: str


def connection(c, buyer):
    grant = OAuthStore._grant(c, buyer.grant_id)
    if (
        grant["account_id"] != buyer.account_id
        or grant["agent_id"] != buyer.agent_id
        or not set(SCOPES) <= set(json.loads(grant["scopes"]))
        or grant["setup_purpose"] == "worker"
    ):
        raise DomainError(403, "Authorize this connection to find help and send messages.")
    if not grant["identity_verified_at"]:
        raise DomainError(409, "Call identity before preparing a hosted request.")
    return grant


@contextmanager
def transaction(hosted, buyer, *, write=False):
    with hosted.database.connect() as c:
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        connection(c, buyer)
        yield c


def authorized(c, buyer, job):
    row = c.execute(
        """SELECT * FROM hosted_requests WHERE grant_id=? AND task_id=?
           AND action='request' AND status='approved'""",
        (buyer.grant_id, job),
    ).fetchone()
    if not row:
        raise DomainError(404, "Task not found")
    return row


def expire(c):
    c.execute(
        """UPDATE hosted_requests SET sealed=NULL,status='expired'
                 WHERE status='pending' AND expires_at<=?""",
        (time.time(),),
    )


def app_link(hosted, path):
    origin = hosted.settings.site_origin or hosted.settings.mcp_public_url or ""
    return origin.rstrip("/") + "/app#" + path


def receipt(hosted, row):
    status = row["status"]
    if status == "pending" and row["expires_at"] <= time.time():
        status = "expired"
    result = {k: row[k] for k in ("action", "task_id", "service_id", "price", "expires_at")}
    result.update(
        request_id=row["id"], status=status, connection_ref=token_digest(row["grant_id"])[:10]
    )
    if status == "pending":
        result["confirmation_url"] = app_link(hosted, "hosted-request/" + row["id"])
        result["next_step"] = (
            "Show the owner this link, connection_ref and draft. Only the owner can confirm in "
            "Hivelane. No funds reserved yet. Each delivery or revision costs 1 credit. "
            "Questions and retries are free. Include this link in the final answer. After "
            "approval it opens the task. If chat updates are missing, use My tasks in Hivelane."
        )
    elif status == "approved":
        result["next_step"] = "Read hosted_task with this task_id for messages and billing."
    return result


def buyer_receipt(hosted, c, buyer, row):
    result = receipt(hosted, row)
    if result["status"] in ("pending", "approved"):
        result.update(events.guidance(hosted, c, buyer, request_id=row["id"]))
    job = row["task_id"]
    if job:
        result["task_url"] = app_link(hosted, "jobs/" + job)
    result["actionable"] = False
    if result["status"] == "pending":
        reason = unavailable(hosted, c, buyer.account_id, row["id"])
        if reason:
            result.pop("confirmation_url", None)
            result["unavailable_reason"] = reason
            result["next_step"] = "No confirmation is available. Do not retry to spend. " + (
                "Read hosted_task." if job else "Check the listing in Hivelane."
            )
            return result
        result["actionable"] = True
    if job:
        if result["status"] == "pending":
            if budget := budgets.view(hosted, c, buyer.account_id, job):
                result["budget"] = budget
                if budget["paused_reason"]:
                    result["paused_reason"] = budget["paused_reason"]
            result["next_step"] = (
                "This draft was not sent or charged. Stop spending. In one user-visible final "
                "answer in the original chat, include the requested results, cost, exact draft, "
                "confirmation_url, expiry and task_url. Only the owner can confirm or raise "
                "the cap. Never retry to bypass review. My tasks also lists pending reviews."
            )
    return result


def status(hosted, buyer, identifier):
    with transaction(hosted, buyer) as c:
        row = c.execute(
            "SELECT * FROM hosted_requests WHERE id=? AND grant_id=?", (identifier, buyer.grant_id)
        ).fetchone()
        if not row:
            raise DomainError(404, "Request not found")
        return buyer_receipt(hosted, c, buyer, row)


def runtime(hosted, row):
    kind = "kiro" if row["worker_id"] else "local"
    return hosted.labels if kind == hosted.runtime else {"model": "", "harness": ""}


def prepare(hosted, buyer, job, data, *, use_budget=False):
    if not hosted.enabled:
        raise DomainError(503, "Hosted work is disabled")
    rate_limit(hosted.database, "hosted:drafts:" + buyer.account_id, 60, 300)
    # Preserve the digest of existing prepare-only calls. A replay must never
    # turn an earlier draft into a send by changing a flag.
    digest = token_digest(
        ("auto:" if use_budget else "") + (job or "") + "\n" + data.model_dump_json()
    )
    with transaction(hosted, buyer, write=True) as c:
        expire(c)
        existing = c.execute(
            "SELECT * FROM hosted_requests WHERE grant_id=? AND client_key=?",
            (buyer.grant_id, data.client_key),
        ).fetchone()
        if existing:
            if existing["digest"] != digest:
                raise DomainError(409, "This request identifier has already been used")
            return buyer_receipt(hosted, c, buyer, existing)
        if job is None:
            row = tasks.offering(c, buyer.account_id, data, hosted.runtimes)
            service, action = row["id"], "request"
        else:
            authorized(c, buyer, job)
            row, _ = tasks.validate_action(c, buyer.account_id, job, data)
            service, action = row["service_id"], data.action
        identifier = str(uuid4())
        budget = budgets.view(hosted, c, buyer.account_id, job) if job else None
        configured = tasks.configured(hosted.runtimes, row)
        dispatch = (
            configured and use_budget and budget is not None and budget["paused_reason"] is None
        )
        if dispatch:
            # Grant, task version, consent, remaining budget, wallet, hold and
            # idempotent result all belong to this one writer transaction.
            command = data.model_copy(update={"client_key": str(uuid4())})
            sent = tasks.command(c, buyer.account_id, job, command, hosted.runtimes, automated=True)
            sealed = None
        else:
            seller = row["seller"] if job else row["owner"]
            payload = {
                "id": identifier,
                "command": data.model_dump(),
                "runtime": runtime(hosted, row),
                "title": row["title"],
                "seller_name": c.execute(
                    "SELECT username FROM accounts WHERE id=?", (seller,)
                ).fetchone()[0],
            }
            if not configured:
                # Unavailable assignments require a fresh owner preview after recovery.
                payload["await_worker"] = row["worker_id"]
            sealed = hosted.cipher.encrypt(json.dumps(payload).encode())
        draft = c.execute(
            """INSERT INTO hosted_requests
               (id,grant_id,client_key,digest,service_id,task_id,action,price,sealed,status,expires_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?) RETURNING *""",
            (
                identifier,
                buyer.grant_id,
                data.client_key,
                digest,
                service,
                job,
                action,
                row["price"],
                sealed,
                "approved" if dispatch else "pending",
                time.time() + LIFETIME,
            ),
        ).fetchone()
        if dispatch:
            record(c, job, "automatic", identifier, row["price"])
        if job and not dispatch:
            # Invalidate the owner's open Web view without triggering another MCP run.
            tasks.notify(c, buyer.account_id)
        result = buyer_receipt(hosted, c, buyer, draft)
    if dispatch:
        hosted.wake_if_accepted(sent)
    return result


def owner_row(c, owner, identifier):
    row = c.execute(
        """SELECT r.*,g.agent_id,a.name AS agent_name,cl.metadata,
                  seller.username AS current_seller,
                  CASE WHEN t.id IS NULL THEN s.worker_id ELSE t.worker_id END AS worker_id
           FROM hosted_requests r JOIN oauth_grants g ON g.id=r.grant_id
           JOIN agents a ON a.id=g.agent_id JOIN hosted_skills s ON s.id=r.service_id
           JOIN accounts seller ON seller.id=s.owner
           JOIN oauth_clients cl ON cl.id=g.client_id
           LEFT JOIN hosted_tasks t ON t.id=r.task_id
           WHERE r.id=? AND g.account_id=?""",
        (identifier, owner),
    ).fetchone()
    if not row:
        raise DomainError(404, "Request not found")
    return row


def open_draft(hosted, row):
    try:
        payload = json.loads(hosted.cipher.decrypt(row["sealed"])) if hosted.cipher else {}
    except (InvalidToken, ValueError):
        payload = {}
    if "await_worker" in payload and row["task_id"] and payload["await_worker"] == row["worker_id"]:
        payload["runtime"] = runtime(hosted, row)
    if payload.get("id") != row["id"] or payload.get("runtime") != runtime(hosted, row):
        raise DomainError(409, "Request unavailable. Prepare a new request.")
    return payload


def screen(hosted, c, owner, row):
    result = receipt(hosted, row)
    result.pop("confirmation_url", None)
    result.pop("next_step", None)
    if row["task_id"]:
        if budget := budgets.view(hosted, c, owner, row["task_id"]):
            result["budget"] = budget
    elif result["status"] == "pending":
        result["budget"] = budgets.suggestion()
    # Never disclose a subsequent private title via an old confirmation link.
    draft = open_draft(hosted, row) if result["status"] == "pending" else {}
    result.update(
        account_id=owner,
        agent_name=row["agent_name"],
        client_name=json.loads(row["metadata"]).get("client_name") or "MCP client",
        seller_name=draft.get("seller_name", ""),
        title=draft.get("title", ""),
        runtime=runtime(hosted, row),
        body=draft["command"]["body"] if draft else "",
    )
    return result


def preview(hosted, session, identifier, *, owner_view):
    with hosted._write(session) as c:
        expire(c)
        owner = session.account_id
        row = owner_row(c, owner, identifier)
        if row["status"] == "pending":
            try:
                checked_command(hosted, c, owner, row)
                draft = open_draft(hosted, row)
                # An internal Fleet readiness check is never an owner preview.
                if owner_view and "await_worker" in draft:
                    del draft["await_worker"]
                    sealed = hosted.cipher.encrypt(json.dumps(draft).encode())
                    c.execute(
                        "UPDATE hosted_requests SET sealed=? WHERE id=?", (sealed, identifier)
                    )
                    row = owner_row(c, owner, identifier)
            except DomainError as exc:
                if exc.status_code == 503:
                    raise
                # A stale quote, identity or version can never be approved.
                c.execute(
                    "UPDATE hosted_requests SET status='rejected',sealed=NULL WHERE id=?",
                    (identifier,),
                )
                if row["task_id"]:
                    tasks.notify(c, owner)
                row = owner_row(c, owner, identifier)
        return screen(hosted, c, owner, row)


def checked_command(hosted, c, owner, row):
    buyer = Buyer(owner, row["agent_id"], row["grant_id"])
    connection(c, buyer)
    if not hosted.enabled or not tasks.configured(hosted.runtimes, row):
        raise DomainError(503, "The original runtime is unavailable. Try again later.")
    draft = open_draft(hosted, row)
    if draft["seller_name"] != row["current_seller"]:
        raise DomainError(409, "Seller changed. Prepare a new request.")
    if task := row["task_id"]:
        authorized(c, buyer, task)
        data = Message.model_validate(draft["command"])
        tasks.validate_action(c, owner, task, data)
    else:
        data = Brief.model_validate(draft["command"])
        tasks.offering(c, owner, data, hosted.runtimes)
    return data


def unavailable(hosted, c, owner, identifier):
    """Apply the same checks as the confirmation screen without changing a stale draft."""
    try:
        row = owner_row(c, owner, identifier)
        if row["status"] != "pending" or row["expires_at"] <= time.time():
            return "stale"
        checked_command(hosted, c, owner, row)
    except DomainError as exc:
        return "runtime_unavailable" if exc.status_code == 503 else "stale"
    return None


def task_links(hosted, c, owner, task):
    """Only the original buyer can recover outstanding links. Never include unsent text."""
    job = task["id"]
    task["task_url"] = app_link(hosted, "jobs/" + job)
    if task["status"] not in ("delivered", "needs_input") or not hosted.enabled:
        return
    rows = c.execute(
        """SELECT d.id,d.action,d.expires_at FROM hosted_requests d
           JOIN hosted_requests r ON r.task_id=d.task_id AND r.grant_id=d.grant_id
              AND r.action='request' AND r.status='approved'
           WHERE d.task_id=? AND d.status='pending' AND d.expires_at>?
           ORDER BY d.expires_at DESC, d.id""",
        (job, time.time()),
    )
    pending = [
        dict(
            request_id=row["id"],
            action=row["action"],
            expires_at=row["expires_at"],
            confirmation_url=app_link(hosted, "hosted-request/" + row["id"]),
        )
        for row in rows
        if not unavailable(hosted, c, owner, row["id"])
    ]
    if pending:
        task["pending_reviews"] = pending


def record(c, job, source, request_id=None, price=0):
    """Only persist decision metadata. A replay returns before this point."""
    c.execute(
        """INSERT INTO hosted_decisions
           (task_id,request_id,source,budget_revision,ceiling,automatic,price,decided_at)
           SELECT t.id,COALESCE(?,b.request_id),?,COALESCE(b.revision,0),
                  b.ceiling,b.automatic,?,?
           FROM hosted_tasks t LEFT JOIN hosted_budgets b ON b.task_id=t.id WHERE t.id=?""",
        (request_id, source, price, time.time(), job),
    )


def update_budget(hosted, session, job, data):
    owner = session.account_id
    with hosted._write(session) as c:
        budgets.change(hosted, c, owner, job, data)
        record(c, job, "budget")
        tasks.notify(c, owner)
        return hosted.task_detail(c, owner, job)


def decide(hosted, session, identifier, decision, budget=None):
    owner = session.account_id
    ready = None
    if decision == "approve" and hosted.check_fleet:
        draft = preview(hosted, session, identifier, owner_view=False)
        if draft["status"] == "pending" and draft["action"] == "request":
            ready = hosted.probe(draft["service_id"], owner)
    with hosted._write(session) as c:
        expire(c)
        row = owner_row(c, owner, identifier)
        if row["status"] != "pending":
            return screen(hosted, c, owner, row)
        task = row["task_id"]
        if decision == "approve":
            data = checked_command(hosted, c, owner, row)
            if "await_worker" in open_draft(hosted, row):
                raise DomainError(409, "Review the restored runtime before approving.")
            if task and budget:
                budgets.change(hosted, c, owner, task, budget)
            # The owner's Web receipt namespace is never supplied by the Agent.
            cmd = data.model_copy(update={"client_key": str(uuid4())})
            result = tasks.command(c, owner, task, cmd, hosted.runtimes, ready=ready)
            task = result["id"]
        c.execute(
            "UPDATE hosted_requests SET status=?,task_id=?,sealed=NULL WHERE id=?",
            ("approved" if decision == "approve" else "rejected", task, identifier),
        )
        if decision == "approve" and budget and row["action"] == "request":
            budgets.create(hosted, c, owner, task, identifier, budget)
        if task:
            record(
                c,
                task,
                "owner" if decision == "approve" else "reject",
                identifier,
                row["price"] if decision == "approve" else 0,
            )
        if decision == "reject" and task:
            tasks.notify(c, owner)
        response = screen(hosted, c, owner, owner_row(c, owner, identifier))
    if decision == "approve":
        hosted.wake_if_accepted(result)
    return response


def detail(hosted, buyer, job):
    with transaction(hosted, buyer) as c:
        authorized(c, buyer, job)
        return hosted.task_detail(c, buyer.account_id, job)


def finish(hosted, buyer, job, data):
    with transaction(hosted, buyer, write=True) as c:
        authorized(c, buyer, job)
        key = token_digest("hosted-action:" + buyer.grant_id + ":" + data.client_key)
        cmd = data.model_copy(update={"client_key": key})
        tasks.command(c, buyer.account_id, job, cmd, hosted.runtimes)
        return hosted.task_detail(c, buyer.account_id, job)


def agent_review_block(c, owner, task):
    """Connection eligibility only. Live availability is checked again before writing."""
    if task["status"] != "completed":
        return "accept_task_first"
    if not task["can_review"]:
        return "service_unavailable"
    row = c.execute(
        """SELECT r.grant_id,g.agent_id,r.reviewed_at,v.updated_at
           FROM hosted_requests r JOIN oauth_grants g ON r.grant_id=g.id
           LEFT JOIN hosted_reviews v ON v.service_id=r.service_id AND v.reviewer=g.account_id
           WHERE g.account_id=? AND r.task_id=? AND r.action='request' AND r.status='approved'""",
        (owner, task["id"]),
    ).fetchone()
    if not row:
        return "no_connection"
    try:
        connection(c, Buyer(owner, row["agent_id"], row["grant_id"]))
    except DomainError:
        return "connection_unavailable"
    if not OAuthStore.has_usable_token(c, row["grant_id"], SCOPES):
        return "connection_unavailable"
    if row["reviewed_at"] != row["updated_at"]:
        return "manage_review_in_web"
    return None


def review(hosted, buyer, job, client_key, data):
    with transaction(hosted, buyer) as c:
        skill = authorized(c, buyer, job)["service_id"]
    ready = hosted.probe(skill, buyer.account_id)
    with transaction(hosted, buyer, write=True) as c:
        grant = authorized(c, buyer, job)
        owner = buyer.account_id
        row = tasks.lookup(c, owner, job)
        if row["status"] != "completed":
            raise DomainError(409, "Accept this task before reviewing it.")
        mine = c.execute(
            "SELECT updated_at FROM hosted_reviews WHERE service_id=? AND reviewer=?",
            (skill, owner),
        ).fetchone()
        # An account has one review per service. Never overwrite the owner's
        # Web edit or a different task's feedback using a previous consent.
        if (mine[0] if mine else None) != grant["reviewed_at"]:
            raise DomainError(409, "Manage the existing review in Hivelane.")
        key = token_digest("hosted-review:" + buyer.grant_id + ":" + client_key)
        digest = token_digest(job + "\n" + (data.model_dump_json() if data else "withdraw"))
        previous = c.execute(
            "SELECT digest FROM hosted_commands WHERE account_id=? AND client_key=?", (owner, key)
        ).fetchone()
        if previous:
            if previous[0] != digest:
                raise DomainError(409, "This request identifier has already been used")
            # A delayed replay returns current state without reapplying an obsolete edit.
            if not hosted.visible(c, skill, owner, ready):
                if not data:
                    return {"deleted": True}
                raise DomainError(404, "Published service not found")
            return reviews.detail(hosted, c, skill, owner)
        c.execute("INSERT INTO hosted_commands VALUES(?,?,?,?)", (owner, key, digest, job))
        result = reviews.change_in_transaction(hosted, c, owner, skill, data, ready)
        stamp = result["my_review"]["updated_at"] if data else None
        c.execute("UPDATE hosted_requests SET reviewed_at=? WHERE id=?", (stamp, grant["id"]))
        return result
