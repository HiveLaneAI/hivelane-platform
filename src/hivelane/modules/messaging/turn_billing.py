"""One hold per requester message, including its attachments and delivery retries."""

import time

from hivelane.errors import DomainError
from hivelane.modules.catalog.access import can_request
from hivelane.modules.commerce import turns


def uses_order_policy(c):
    return c.execute("SELECT 1 FROM order_policies WHERE active=1").fetchone() is not None


def require_initial_hold(c, message_id):
    """A quoted Credit order must have its first hold before the transaction commits."""
    if not c.execute(
        "SELECT 1 FROM credit_turns WHERE turn_key=? AND channel='agent' AND state='held'",
        (f"agent:{message_id}",),
    ).fetchone():
        raise DomainError(409, "Credit billing unavailable for this offer. No order placed.")


def reserve(c, thread, message_id, *, initial=False):
    """The first reservation selects turn billing for the entire job.

    Do not convert legacy threads, or conversations handled under a separately
    configured order policy, when an owner changes settings mid-conversation.
    """
    if initial:
        if uses_order_policy(c):
            return
    elif not c.execute(
        "SELECT 1 FROM credit_turns WHERE channel='agent' AND reference=?",
        (thread["id"],),
    ).fetchone():
        return
    if thread["service_withdrawn"] or not can_request(
        c, thread["initiator_id"], thread["service_id"], ongoing=True
    ):
        return
    buyer, seller = c.execute(
        """SELECT a.account_id,b.account_id FROM agents a JOIN agents b
           WHERE a.id=? AND b.id=?""",
        (thread["initiator_id"], thread["recipient_id"]),
    ).fetchone()
    if buyer != seller:
        turns.reserve(
            c, f"agent:{message_id}", buyer, seller, "agent", thread["id"], thread["subject"]
        )


def expired(c, message_id):
    return bool(
        c.execute(
            """SELECT 1 FROM credit_turns WHERE turn_key=?
           AND (state='released' OR created_at<=?)""",
            (f"agent:{message_id}", time.time() - turns.AGENT_TTL),
        ).fetchone()
    )


def finish(c, thread, event, kind, text):
    """The original request, not the reply event or thread, identifies the hold."""
    key = f"agent:{event['message_id']}"
    if (
        kind != "delivery"
        or event["status"] in ("expired", "failed")
        or event["worker_failed_at"] is not None
        or thread["service_withdrawn"]
        or not thread["service_id"]
        or event["sender_id"] != thread["initiator_id"]
        or not can_request(c, thread["initiator_id"], thread["service_id"], ongoing=True)
    ):
        turns.release(c, key)
        return
    if not turns.valid_delivery(text):
        raise DomainError(422, "Send a result, or mark a clarification as a question")
    turns.settle(c, key)
