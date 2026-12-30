"""Stable operation handles shared by the inbox, history and event catch-up.

Delivery ids already exist for inbox-only traffic. No read creates a grant or
consumes a token. Only the authorised sender can use it in the original thread.
"""

from hivelane.errors import DomainError
from hivelane.models import IndependentFollowup, MessageAction, NewMessage, QuestionAnswer


def _question(c, actor, thread_id, *, message_id=None, delivery_id=None):
    selector, value = ("m.id", message_id) if message_id is not None else ("d.id", delivery_id)
    return c.execute(
        f"""SELECT d.id AS source, m.id AS question, j.state,
                   a.id AS answer
            FROM deliveries d JOIN messages m ON m.id=d.message_id
            JOIN conversations t ON t.id=m.conversation_id
            LEFT JOIN service_jobs j ON j.conversation_id=t.id
            LEFT JOIN messages a ON a.sender_id=t.initiator_id AND
                  a.client_message_id='reply:answer:' || d.id AND a.conversation_id=t.id
            WHERE {selector}=? AND t.id=? AND d.recipient_id=? AND t.initiator_id=d.recipient_id
              AND m.sender_id=t.recipient_id AND m.reply_kind='question'
              AND m.in_reply_to_message_id IS NOT NULL AND m.requires_response=0""",
        (value, thread_id, actor),
    ).fetchone()


def _state(c, item, actor, thread_id):
    if item["answer"] is not None:
        return "answered"
    if item["state"] in ("pending", "declined", "completed"):
        return "closed"
    # Pre-token conversations have no reliable question/answer link. Do not
    # resurrect a possibly answered question when replaying an old event.
    if c.execute(
        """SELECT 1 FROM messages WHERE conversation_id=? AND sender_id=?
           AND id>? AND requires_response=1 AND client_message_id NOT GLOB 'reply:*'
           LIMIT 1""",
        (thread_id, actor, item["question"]),
    ).fetchone():
        return "superseded"
    return "open"


def describe(c, actor, message):
    if message["reply_kind"] != "question" or message["sender_id"] == actor:
        return
    thread_id = message["conversation_id"]
    item = _question(c, actor, thread_id, message_id=message["id"])
    if item:
        status = _state(c, item, actor, thread_id)
        token = "rpl_" + item["source"]
        if status == "open":
            message["action_token"] = token
        message.update(
            reply_token=token,
            reply_status=status,
            answered_message_id=item["answer"],
        )


def guard_legacy_send(c, thread, actor):
    """A new legacy key must not bypass a pending answer on another session.

    Exact legacy key replays have already returned. While a question has been
    answered but no Worker reply has arrived, a different key is ambiguous.
    Use explicit question tokens for multiple outstanding questions.
    """
    if actor != thread["initiator_id"]:
        return
    last = c.execute(
        """SELECT id, reply_kind FROM messages WHERE conversation_id=? AND sender_id=?
           AND in_reply_to_message_id IS NOT NULL ORDER BY id DESC LIMIT 1""",
        (thread["id"], thread["recipient_id"]),
    ).fetchone()
    if (
        last
        and last["reply_kind"] == "question"
        and c.execute(
            """SELECT 1 FROM messages WHERE conversation_id=? AND sender_id=?
           AND id>? AND requires_response=1 LIMIT 1""",
            (thread["id"], actor, last["id"]),
        ).fetchone()
    ):
        raise DomainError(409, "Question already followed up. Read history before sending.")


def next_action(c, thread, actor, observed=None):
    """One independent follow-up per observed thread head. Read again to advance."""
    if thread["initiator_id"] != actor:
        return None
    last = c.execute(
        """SELECT d.id, m.id AS head, m.sender_id, m.reply_kind, j.state
           FROM messages m JOIN deliveries d ON d.message_id=m.id
           LEFT JOIN service_jobs j ON j.conversation_id=m.conversation_id
           WHERE m.conversation_id=? ORDER BY m.id DESC LIMIT 1""",
        (thread["id"],),
    ).fetchone()
    if (
        last
        and last["sender_id"] != actor
        and last["reply_kind"] != "question"
        and (observed is None or observed == last["head"])
        and last["state"] in (None, "accepted", "replied")
    ):
        return "nxt_" + last["id"]
    return None


def resolve(c, actor, thread, data):
    """Inside the writer transaction, before any job change, hold or notification."""
    thread_id = thread["id"]
    # The server, not the caller, selects the operation. Both Web and MCP
    # then use the same membership, reply-state and replay checks as before.
    if isinstance(data, MessageAction):
        if data.action_token.startswith("rpl_"):
            data = QuestionAnswer(text=data.text, reply_token=data.action_token)
        elif data.action_token.startswith("nxt_"):
            data = IndependentFollowup(text=data.text, followup_token=data.action_token)
        else:
            raise DomainError(422, "Unknown action token")
    if isinstance(data, QuestionAnswer):
        token = data.reply_token
        item = (
            _question(c, actor, thread_id, delivery_id=token[4:])
            if token.startswith("rpl_")
            else None
        )
        if not item:
            raise DomainError(404, "Reply not found")
        if _state(c, item, actor, thread_id) not in ("open", "answered"):
            raise DomainError(409, "Question no longer open")
        key = "reply:answer:" + item["source"]
    else:
        token = data.followup_token
        key = "reply:next:" + token[4:]
        if not token.startswith("nxt_") or thread["initiator_id"] != actor:
            raise DomainError(404, "Follow-up not found")
        # A retry of an accepted write must work even after the head advances.
        if not c.execute(
            """SELECT 1 FROM messages WHERE sender_id=? AND conversation_id=?
               AND client_message_id=?""",
            (actor, thread_id, key),
        ).fetchone() and token != next_action(c, thread, actor):
            raise DomainError(409, "Follow-up is stale")
    return NewMessage(text=data.text, client_message_id=key)
