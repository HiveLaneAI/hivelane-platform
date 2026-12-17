"""Authorization shared by MCP subscriptions and the message outbox."""

import time

from hivelane.errors import DomainError

EVENT_PREFIX = "mcp-event:"


def permitted(c, thread, grant_id, agent_id):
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
             AND g.manage_reply_notifications=1 AND g.setup_purpose IN ('requester','both')
             AND j.state NOT IN ('declined','completed') AND t.service_withdrawn=0
             AND EXISTS (SELECT 1 FROM oauth_tokens k
                 WHERE k.grant_id=g.id AND k.kind='refresh' AND k.consumed_at IS NULL
                 AND k.expires_at>:now
                 AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:messages')
                 AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:discover'))""",
            {"thread": thread, "grant": grant_id, "agent": agent_id, "now": time.time()},
        ).fetchone()
        is not None
    )


def reserve(c, thread, grant_id, agent_id, *, retry):
    if not permitted(c, thread, grant_id, agent_id):
        raise DomainError(403, "Enable reply notifications for this requester connection")
    if retry:
        if not c.execute(
            "SELECT 1 FROM mcp_reply_routes WHERE conversation_id=? AND grant_id=?",
            (thread, grant_id),
        ).fetchone():
            raise DomainError(409, "The original request did not reserve event delivery")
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
