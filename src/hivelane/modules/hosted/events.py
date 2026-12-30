"""Authorize the buyer's original grant for a single hosted order callback."""

import time
from uuid import uuid4

NAME = "hosted_task.updated"


def permitted(c, grant, agent, *, request_id=None, task_id=None, final=False):
    """Resolve either handle to the initial draft without exposing other grants' tasks."""
    return c.execute(
        """SELECT r.id AS request_id, r.task_id, t.version, t.updated_at, t.status
           FROM hosted_requests r
           JOIN oauth_grants g ON g.id=r.grant_id
           JOIN agents a ON a.id=g.agent_id AND a.account_id=g.account_id
           JOIN accounts u ON u.id=g.account_id
           LEFT JOIN hosted_tasks t ON t.id=r.task_id AND t.buyer=g.account_id
           WHERE r.action='request' AND r.grant_id=:grant AND g.agent_id=:agent
           AND (r.id=:request OR r.task_id=:task)
           AND ((r.status='pending' AND r.expires_at>:now AND r.id=:request)
                OR (r.status='approved' AND (
                  t.status IN ('requested','accepted','needs_input','delivered')
                  OR (:final AND t.status IN ('declined','failed')))))
           AND g.revoked_at IS NULL AND g.identity_verified_at IS NOT NULL
           AND g.manage_reply_notifications=1 AND g.setup_purpose IN ('requester','both')
           AND a.active=1 AND u.must_change_password=0
           AND EXISTS (SELECT 1 FROM oauth_tokens k WHERE k.grant_id=g.id
               AND k.kind='refresh' AND k.consumed_at IS NULL AND k.expires_at>:now
               AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:messages')
               AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:discover'))
           AND EXISTS (SELECT 1 FROM json_each(g.scopes) WHERE value='hivelane:messages')
           AND EXISTS (SELECT 1 FROM json_each(g.scopes) WHERE value='hivelane:discover')""",
        dict(
            grant=grant, agent=agent, request=request_id, task=task_id, now=time.time(), final=final
        ),
    ).fetchone()


def guidance(hosted, c, buyer, *, request_id=None, task_id=None):
    if (
        not (hosted.settings.mcp_event_callbacks or hosted.settings.mcp_event_stream)
        or not hosted.enabled
    ):
        return {}
    if request_id and not task_id:
        row = c.execute(
            "SELECT task_id FROM hosted_requests WHERE id=? AND grant_id=?",
            (request_id, buyer.grant_id),
        ).fetchone()
        task_id = row[0] if row else None
    root = permitted(
        c,
        buyer.grant_id,
        buyer.agent_id,
        request_id=None if task_id else request_id,
        task_id=task_id,
    )
    if not root:
        return {}
    active = c.execute(
        "SELECT subscription_id FROM mcp_hosted_routes WHERE request_id=? AND expires_at>?",
        (root["request_id"], time.time()),
    ).fetchone()
    if active and active[0].startswith("push_"):
        setup = (
            "Keep this session open for updates. After reconnecting read the current task "
            "once with wait_seconds=0. "
        )
    elif active:
        setup = (
            "Keep the existing subscription. Renew before refreshBefore with events/subscribe "
            "on the same key and destination. Do not create a second subscription. "
        )
    elif task_id:
        setup = (
            "No active subscription. Do not assume automatic updates. "
            "Continue with hosted_task on this task_id. "
        )
    elif hosted.settings.mcp_event_stream and not hosted.settings.mcp_event_callbacks:
        setup = (
            "Open events/stream in this chat before presenting the confirmation link. "
            "Keep this session open. Read hosted_request_status once after subscribing. "
        )
    elif request_id == root["request_id"] and not task_id:
        setup = (
            "Subscribe once in this chat using this name and arguments before presenting "
            "the confirmation link. Use the mode advertised by events/list. "
            "Push requires an open session. For webhook the host calls events/subscribe privately. "
            "Read hosted_request_status once after subscribing. "
        )
    else:
        setup = "No active subscription. Do not assume automatic updates. "
    return {
        "events": {
            "name": NAME,
            "active": active is not None,
            "arguments": {"request_id": root["request_id"]},
            "instructions": (
                "Only with owner approval and native MCP Events in this chat: "
                + setup
                + "Per update, read hosted_task once with the event task_id and wait_seconds=0. "
                "Process each version once. When work is ready or the owner must decide, "
                "notify the owner in the originating chat with one visible final answer containing "
                "the results, cost, task_url and any pending confirmation_url. If the host cannot "
                "display updates, use My tasks. Do not poll while subscribed. Without a "
                "subscription, use Basic on the same order if allowed. After approval, use "
                "hosted_task with its wait limits. Never resubmit to switch modes."
            ),
        }
    }


def claim(c, now, limit):
    """Lease one coalesced notification in the delivery worker's write transaction."""
    c.execute(
        """UPDATE hosted_attempts SET finished_at=?,outcome=CASE
            WHEN EXISTS(SELECT 1 FROM mcp_hosted_routes r
              WHERE r.request_id=hosted_attempts.request_id
              AND r.lease_token=hosted_attempts.id AND r.expires_at<=?) THEN 'expired'
            WHEN started_at<=? THEN 'lease_expired' ELSE 'superseded' END
           WHERE outcome='in_flight' AND (started_at<=? OR NOT EXISTS(
              SELECT 1 FROM mcp_hosted_routes r WHERE r.request_id=hosted_attempts.request_id
              AND r.lease_token=hosted_attempts.id AND r.expires_at>?))""",
        (now, now, now - 60, now - 60, now),
    )
    # A crashed final attempt has no remaining retry. Do not keep it queued forever.
    c.execute(
        """UPDATE mcp_hosted_routes SET next_attempt_at=NULL,lease_token=NULL
           WHERE next_attempt_at<=? AND attempts>=?""",
        (now, limit),
    )
    row = c.execute(
        """UPDATE mcp_hosted_routes SET attempts=attempts+1, next_attempt_at=?, lease_token=?
           WHERE request_id=(SELECT m.request_id FROM mcp_hosted_routes m
               JOIN hosted_requests r ON r.id=m.request_id
               JOIN oauth_grants g ON g.id=r.grant_id
               WHERE m.next_attempt_at<=? AND m.expires_at>? AND m.attempts<?
               AND NOT EXISTS(SELECT 1 FROM hosted_attempts h
                   WHERE h.agent_id=g.agent_id AND h.outcome='in_flight')
               AND NOT EXISTS(SELECT 1 FROM deliveries d WHERE d.recipient_id=g.agent_id
                   AND d.status='in_flight' AND d.lease_until>?)
               ORDER BY m.next_attempt_at,m.created_at LIMIT 1)
           RETURNING request_id, version, lease_token, attempts""",
        (now + 60, str(uuid4()), now, now, limit, now),
    ).fetchone()
    if not row:
        return None
    c.execute(
        """INSERT INTO hosted_attempts
            (id,request_id,task_id,grant_id,agent_id,version,attempt,started_at,outcome)
           SELECT ?,r.id,r.task_id,r.grant_id,g.agent_id,?,?,?,'in_flight'
           FROM hosted_requests r JOIN oauth_grants g ON r.grant_id=g.id WHERE r.id=?""",
        (row["lease_token"], row["version"], row["attempts"], now, row["request_id"]),
    )
    return dict(row, hosted=True)


def finish(c, event, retry_at, *, status, code, error):
    c.execute(
        """UPDATE hosted_attempts SET finished_at=?,http_status=?,error=?,
              outcome=CASE WHEN EXISTS(
                 SELECT 1 FROM mcp_hosted_routes r WHERE r.request_id=hosted_attempts.request_id
                    AND r.lease_token=hosted_attempts.id) THEN ? ELSE 'superseded' END
           WHERE id=? AND outcome='in_flight'""",
        (
            time.time(),
            code,
            error,
            "retry" if retry_at is not None else status,
            event["lease_token"],
        ),
    )
    # Keep a declined/failed task's original endpoint only for this last notice.
    # Never allow a new subscription or renew it after the task closes.
    if retry_at is None:
        c.execute(
            """DELETE FROM mcp_hosted_routes
               WHERE request_id=? AND version=? AND lease_token=? AND EXISTS(
                   SELECT 1 FROM hosted_requests r JOIN hosted_tasks t ON t.id=r.task_id
                   WHERE r.id=mcp_hosted_routes.request_id AND t.status IN ('declined','failed')
               )""",
            (event["request_id"], event["version"], event["lease_token"]),
        )
    # A newer task update, expired route or concurrent unsubscribe supersedes this lease.
    c.execute(
        """UPDATE mcp_hosted_routes SET next_attempt_at=?, lease_token=NULL
           WHERE request_id=? AND version=? AND lease_token=?""",
        (retry_at, event["request_id"], event["version"], event["lease_token"]),
    )


def route(c, delivery):
    row = c.execute(
        """SELECT s.*, r.task_id, r.grant_id, g.agent_id FROM mcp_hosted_routes s
           JOIN hosted_requests r ON r.id=s.request_id JOIN oauth_grants g ON g.id=r.grant_id
           WHERE s.request_id=? AND s.version=? AND s.lease_token=?
             AND s.expires_at>? AND s.next_attempt_at>?""",
        (
            delivery["request_id"],
            delivery["version"],
            delivery["lease_token"],
            time.time(),
            time.time(),
        ),
    ).fetchone()
    if row and permitted(
        c, row["grant_id"], row["agent_id"], request_id=row["request_id"], final=True
    ):
        return row


def purge(c, now):
    c.execute(
        """DELETE FROM hosted_attempts WHERE rowid IN
          (SELECT rowid FROM hosted_attempts WHERE finished_at<? ORDER BY finished_at LIMIT 512)""",
        (now - 30 * 86400,),
    )
    c.execute("UPDATE mcp_hosted_routes SET expires_at=0 WHERE expires_at<=?", (now,))
    c.execute(
        "UPDATE mcp_hosted_routes SET previous_key=NULL,rotate_until=NULL WHERE rotate_until<=?",
        (now,),
    )
    c.execute(
        """DELETE FROM mcp_hosted_routes WHERE request_id IN
           (SELECT id FROM hosted_requests WHERE status='pending' AND expires_at<=?)""",
        (now,),
    )
