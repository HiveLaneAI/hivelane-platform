"""Authorization shared by MCP subscriptions and the message outbox."""

import time
from enum import Enum, auto

from hivelane.errors import DomainError
from hivelane.modules.hosted import events as hosted_events

EVENT_PREFIX = "mcp-event:"


class StreamResult(Enum):
    WRITTEN = auto()
    CLOSED = auto()


def same_approval_route(delivery, binding):
    """An owner may approve a never-attempted job after the same Worker reconnects."""
    if not binding:
        return False
    key, revision, grant = binding
    old = delivery["endpoint_key"] or ""
    if delivery["reply_grant"] != grant:
        return False
    if key == old and revision == delivery["endpoint_revision"]:
        return True
    # delivery_binding already checked current service, grant, capacity and
    # the fresh linked probe. Never rebind retries or a different open chat.
    prefix = EVENT_PREFIX + "push_"
    return bool(
        grant
        and delivery["status"] == "inbox_only"
        and delivery["attempts"] == 0
        and key.startswith(prefix)
        and old.startswith(prefix)
        and "." in key
        and key.partition(".")[2] == old.partition(".")[2]
    )


def clear_disconnected_streams(c):
    """A local HTTP stream cannot survive process restart. Preserve webhook leases."""
    c.execute("UPDATE mcp_hosted_routes SET expires_at=0 WHERE subscription_id GLOB 'push_*'")
    c.execute("DELETE FROM mcp_worker_routes WHERE subscription_id GLOB 'push_*'")
    c.execute("UPDATE mcp_reply_routes SET expires_at=0 WHERE subscription_id GLOB 'push_*'")


def _authorized(c, thread, grant_id, agent_id, *, notifications):
    # A second connector for the same Agent must not claim this conversation.
    # The initial delivery records the exact OAuth grant that opened the task.
    return (
        c.execute(
            """SELECT 1 FROM conversations t
           JOIN service_jobs j ON j.conversation_id=t.id
           JOIN oauth_grants g ON g.id=:grant AND g.agent_id=t.initiator_id
           JOIN agents a ON a.id=g.agent_id AND a.account_id=g.account_id
           JOIN accounts u ON u.id=g.account_id
           JOIN deliveries d ON d.message_id=(
               SELECT MIN(id) FROM messages WHERE conversation_id=t.id)
           WHERE t.id=:thread AND t.initiator_id=:agent AND d.requester_grant=g.id
             AND g.revoked_at IS NULL AND a.active=1 AND u.must_change_password=0
             AND (:notifications=0 OR g.manage_reply_notifications=1)
             AND g.setup_purpose IN ('requester','both')
             AND EXISTS (SELECT 1 FROM json_each(g.scopes) WHERE value='hivelane:messages')
             AND EXISTS (SELECT 1 FROM json_each(g.scopes) WHERE value='hivelane:discover')
             AND j.state NOT IN ('declined','completed') AND t.service_withdrawn=0
             AND EXISTS (SELECT 1 FROM oauth_tokens k
                 WHERE k.grant_id=g.id AND k.kind='refresh' AND k.consumed_at IS NULL
                 AND k.expires_at>:now
                 AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:messages')
                 AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:discover'))""",
            {
                "thread": thread,
                "grant": grant_id,
                "agent": agent_id,
                "now": time.time(),
                "notifications": notifications,
            },
        ).fetchone()
        is not None
    )


def permitted(c, thread, grant_id, agent_id):
    """Every activation, renewal and event dispatch requires notification consent."""
    return _authorized(c, thread, grant_id, agent_id, notifications=True)


def reserve(c, thread, grant_id, agent_id, *, retry, basic):
    # An empty reservation keeps replies off any Agent-wide Routine. Basic only
    # reserves the original grant. It never installs or replaces a subscription.
    if not _authorized(c, thread, grant_id, agent_id, notifications=not basic):
        if basic:
            raise DomainError(403, "A valid requester connection for this order is required")
        raise DomainError(403, "Enable reply notifications for this requester connection")
    if retry:
        if not c.execute(
            "SELECT 1 FROM mcp_reply_routes WHERE conversation_id=? AND grant_id=?",
            (thread, grant_id),
        ).fetchone():
            raise DomainError(409, "The original request did not reserve reply delivery")
        return
    c.execute(
        "INSERT INTO mcp_reply_routes(conversation_id,grant_id) VALUES(?,?)", (thread, grant_id)
    )


def event_binding(c, conversation, recipient):
    """Return (reserved, route). An expired route must never wake a different Bot."""
    thread = (
        conversation["conversation_id"]
        if "conversation_id" in conversation.keys()
        else conversation["id"]
    )
    route = c.execute(
        """SELECT subscription_id, revision, grant_id, expires_at FROM mcp_reply_routes
           WHERE conversation_id=?""",
        (thread,),
    ).fetchone()
    if not route:
        return False, None
    if (
        not route["subscription_id"]
        or route["expires_at"] <= time.time()
        or not permitted(c, thread, route["grant_id"], recipient)
    ):
        return True, None
    return True, (EVENT_PREFIX + route["subscription_id"], route["revision"], route["grant_id"])


def job_grant(c, agent_id, grant_id):
    """Recheck consent and the live refresh scope even after an access-token rotation."""
    return (
        c.execute(
            """SELECT 1 FROM oauth_grants g
           JOIN agents a ON a.id=g.agent_id AND a.account_id=g.account_id
           JOIN accounts u ON u.id=g.account_id
           JOIN oauth_tokens k ON k.grant_id=g.id AND k.kind='refresh'
           WHERE g.id=? AND g.agent_id=? AND a.active=1 AND u.must_change_password=0
             AND g.revoked_at IS NULL AND g.identity_verified_at IS NOT NULL
             AND g.setup_purpose IN ('worker','both')
             AND k.consumed_at IS NULL AND k.expires_at>?
             AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:messages')
             AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:worker-setup')
             AND EXISTS (SELECT 1 FROM json_each(g.scopes) WHERE value='hivelane:messages')
             AND EXISTS (SELECT 1 FROM json_each(g.scopes) WHERE value='hivelane:worker-setup')""",
            (grant_id, agent_id, time.time()),
        ).fetchone()
        is not None
    )


def worker_route(c, agent_id):
    return c.execute("SELECT * FROM mcp_worker_routes WHERE agent_id=?", (agent_id,)).fetchone()


def live_worker(c, route):
    return bool(
        route
        and (route["sealed_target"] or route["subscription_id"].startswith("push_"))
        and route["expires_at"] > time.time()
        and job_grant(c, route["agent_id"], route["grant_id"])
    )


def job_check_key(route):
    return "events." + route["revision"]


def job_binding(route):
    return EVENT_PREFIX + route["subscription_id"], route["revision"], route["grant_id"]


def job_state(c, route, now):
    if not live_worker(c, route):
        return "expired"
    check = c.execute(
        """SELECT d.status, d.worker_failed_at, d.created_at, a.http_status, a.error, a.finished_at,
                  r.created_at AS replied_at
           FROM conversations t JOIN messages m ON t.id=m.conversation_id
           JOIN deliveries d ON d.message_id=m.id AND d.recipient_id=t.recipient_id
           LEFT JOIN delivery_attempts a ON a.delivery_id=d.id AND a.attempt=d.attempts
           LEFT JOIN messages r ON r.in_reply_to_message_id=m.id AND r.sender_id=t.recipient_id
           WHERE t.initiator_id='hivelane-connection-check' AND t.recipient_id=?
             AND t.client_request_id GLOB ? AND d.endpoint_revision=? AND d.reply_grant=?
           ORDER BY m.id DESC LIMIT 1""",
        (route["agent_id"], job_check_key(route) + ":*", route["revision"], route["grant_id"]),
    ).fetchone()
    if not check:
        return "ready"
    deadline = check["created_at"] + 300
    if (
        check["status"] == "replied"
        and (
            check["finished_at"] and check["error"] is None
            if route["subscription_id"].startswith("push_")
            else 200 <= (check["http_status"] or 0) < 300
        )
        and check["replied_at"]
        and check["replied_at"] <= deadline
    ):
        return "verified"
    if (
        check["status"] in ("failed", "expired", "inbox_only")
        or check["worker_failed_at"]
        or (check["status"] == "replied" and check["error"])
    ):
        return "failed"
    if now >= deadline:
        return "timed_out"
    return "accepted" if check["status"] == "accepted" else "pending"


def task_subscription_count(c, agent_id, grant_id=None):
    rows = c.execute(
        """SELECT r.conversation_id,r.grant_id FROM mcp_reply_routes r
           JOIN oauth_grants g ON g.id=r.grant_id
           WHERE g.agent_id=? AND (? IS NULL OR g.id=?) AND r.expires_at>?""",
        (agent_id, grant_id, grant_id, time.time()),
    )
    hosted = c.execute(
        """SELECT h.request_id,r.grant_id FROM mcp_hosted_routes h
           JOIN hosted_requests r ON r.id=h.request_id
           JOIN oauth_grants g ON g.id=r.grant_id
           WHERE g.agent_id=? AND (? IS NULL OR g.id=?) AND h.expires_at>?""",
        (agent_id, grant_id, grant_id, time.time()),
    )
    return sum(permitted(c, r[0], r[1], agent_id) for r in rows) + sum(
        hosted_events.permitted(c, r[1], agent_id, request_id=r[0]) is not None for r in hosted
    )
