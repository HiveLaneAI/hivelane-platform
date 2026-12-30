import time
from contextlib import contextmanager

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.models import IndependentFollowup, MessageAction, NewMessage, QuestionAnswer
from hivelane.modules.catalog.access import can_request
from hivelane.modules.commerce import turns
from hivelane.modules.messaging import reply_tokens, turn_billing
from hivelane.modules.messaging.event_routes import (
    EVENT_PREFIX,
    live_worker,
    same_approval_route,
    worker_route,
)
from hivelane.modules.messaging.repository import (
    CONNECTION_CHECK_AGENT_ID,
    MessagingRepository,
    delivery_binding,
)
from hivelane.modules.messaging.repository import message_dict as message_dict

EVENT_PAGE_SIZE = 100


class Messaging:
    def __init__(self, database: Database, endpoints=None):
        self.database = database
        self.repository = MessagingRepository(database, endpoints)

    def send_message(
        self,
        agent_id: str,
        conversation_id: str,
        data: NewMessage | MessageAction | QuestionAnswer | IndependentFollowup,
        *,
        requester_grant=None,
    ) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            conversation = self.conversation_for(connection, conversation_id, agent_id)
            token_write = not isinstance(data, NewMessage)
            if token_write:
                data = reply_tokens.resolve(connection, agent_id, conversation, data)
            return self.repository.insert_message(
                connection,
                conversation,
                agent_id,
                data,
                requester_grant=requester_grant,
                external_key=not token_write,
            )

    def decide(self, agent_id, conversation_id, decision):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            thread = self.conversation_for(c, conversation_id, agent_id, owner_review=True)
            job = c.execute(
                "SELECT state FROM service_jobs WHERE conversation_id=?", (conversation_id,)
            ).fetchone()
            worker = agent_id == thread["recipient_id"]
            allowed = ("approve", "decline") if worker else ("complete", "cancel")
            if not job or decision not in allowed:
                raise DomainError(403, "This decision is not available to this participant")
            if decision == "cancel":
                if job["state"] not in ("pending", "accepted", "replied"):
                    raise DomainError(409, "Only an open task can be canceled")
                state = "declined"
                c.execute(
                    """UPDATE deliveries SET status='expired', last_error='task_closed'
                       WHERE status='pending' AND message_id IN (
                           SELECT id FROM messages WHERE conversation_id=?)""",
                    (conversation_id,),
                )
            elif decision == "complete":
                if job["state"] != "replied":
                    raise DomainError(409, "Only a task with a reply can be marked complete")
                state = "completed"
            else:
                if job["state"] != "pending":
                    raise DomainError(409, "Only a pending task can be reviewed")
                state = "accepted" if decision == "approve" else "declined"
            c.execute(
                "UPDATE service_jobs SET state=? WHERE conversation_id=?", (state, conversation_id)
            )
            if state in ("declined", "completed"):
                turns.release_thread(c, "agent", conversation_id)
            if decision == "approve":
                delivery = c.execute(
                    """SELECT d.* FROM deliveries d JOIN messages m ON m.id=d.message_id
                       WHERE m.conversation_id=? AND d.recipient_id=? ORDER BY m.id LIMIT 1""",
                    (conversation_id, agent_id),
                ).fetchone()
                if turn_billing.expired(c, delivery["message_id"]):
                    raise DomainError(
                        409, "The request has expired. Ask the client to start a new task."
                    )
                routes = self.repository.endpoints.delivery_routes()
                binding = delivery_binding(c, routes, thread, agent_id, delivery["requester_grant"])
                if not same_approval_route(delivery, binding) or not can_request(
                    c, thread["initiator_id"], thread["service_id"]
                ):
                    raise DomainError(409, "The original service or delivery route is unavailable")
                now = time.time()
                updated = c.execute(
                    """UPDATE deliveries SET status='pending',created_at=?,next_attempt_at=?,
                       endpoint_key=?,endpoint_revision=?
                       WHERE id=? AND status='inbox_only' AND attempts=0""",
                    (now, now, binding[0], binding[1], delivery["id"]),
                )
                if updated.rowcount:
                    c.mark_delivery(delivery["message_id"])
            return {"job_status": state}

    def progress(self, agent_id, report):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            event = c.execute(
                """SELECT d.message_id,d.status,d.attempts,d.worker_started_at,d.worker_failed_at,
                   d.failure_code,
                   m.requires_response FROM deliveries d JOIN messages m ON m.id=d.message_id
                   WHERE d.id=? AND d.recipient_id=?""",
                (report.request_id, agent_id),
            ).fetchone()
            if event is None:
                raise DomainError(404, "Event not found")
            if (
                not event["requires_response"]
                or not event["attempts"]
                or event["status"] == "replied"
            ):
                raise DomainError(409, "This event cannot receive Worker progress")
            failed = report.status == "failed"
            if failed != bool(report.reason):
                raise DomainError(422, "Provide a reason only for a failed turn")
            if event["worker_failed_at"] is not None and report.reason != event["failure_code"]:
                raise DomainError(409, "This Worker turn has already failed")
            now = time.time()
            updated = c.execute(
                """UPDATE deliveries SET worker_started_at=COALESCE(worker_started_at,?),
                   worker_failed_at=COALESCE(worker_failed_at,?),failure_code=?,
                   status=CASE WHEN status='pending' THEN 'failed' ELSE status END
                   WHERE id=? RETURNING status""",
                (
                    None if failed else now,
                    now if failed else None,
                    report.reason,
                    report.request_id,
                ),
            ).fetchone()
            # A start after a retryable transport failure also ends the retry.
            if failed or updated["status"] in ("failed", "expired"):
                turns.release(c, f"agent:{event['message_id']}")
            return {"request_id": report.request_id, "execution_status": report.status}

    def reply(
        self, agent_id: str, request_id: str, result: str, *, kind=None, requester_grant=None
    ) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            event = connection.execute(
                """SELECT d.*,m.conversation_id,m.requires_response,m.sender_id FROM deliveries d
                   JOIN messages m ON m.id=d.message_id WHERE d.id=? AND d.recipient_id=?""",
                (request_id, agent_id),
            ).fetchone()
            if event is None:
                raise DomainError(404, "Event not found")
            if event["sender_id"] == CONNECTION_CHECK_AGENT_ID and not event["attempts"]:
                raise DomainError(409, "The test webhook is still queued for delivery")
            if event["sender_id"] == CONNECTION_CHECK_AGENT_ID and (
                event["endpoint_key"] or ""
            ).startswith(EVENT_PREFIX):
                route = worker_route(connection, agent_id)
                if (
                    not requester_grant
                    or requester_grant.id != event["reply_grant"]
                    or not live_worker(connection, route)
                    or route["revision"] != event["endpoint_revision"]
                ):
                    raise DomainError(403, "Reply through the connection that subscribed to jobs")
            if (
                event["sender_id"] == CONNECTION_CHECK_AGENT_ID
                and event["endpoint_key"] == agent_id
            ):
                binding = connection.execute(
                    "SELECT grant_id FROM worker_receivers WHERE agent_id=? AND revision=?",
                    (agent_id, event["endpoint_revision"]),
                ).fetchone()
                if (
                    binding
                    and binding[0]
                    and (not requester_grant or requester_grant.id != binding[0])
                ):
                    raise DomainError(
                        403, "Reply through the connection that registered this Worker"
                    )
            if not event["requires_response"]:
                raise DomainError(
                    409,
                    "This is a result notification. Send a new question explicitly to follow up.",
                )
            conversation = self.conversation_for(connection, event["conversation_id"], agent_id)
            message = self.repository.insert_message(
                connection,
                conversation,
                agent_id,
                NewMessage(
                    text=result,
                    client_message_id=f"reply:{request_id}",
                    requires_response=False,
                ),
                in_reply_to_message_id=event["message_id"],
                requester_grant=requester_grant,
                reply_kind=kind,
            )
            if not message["duplicate"]:
                turn_billing.finish(connection, conversation, event, kind, message["text"])
            connection.execute(
                "UPDATE deliveries SET status='replied',lease_token=NULL,"
                "lease_until=NULL,last_error=NULL "
                "WHERE id=?",
                (request_id,),
            )
            return message

    conversation_for = staticmethod(MessagingRepository.conversation_for)

    def conversations(self, *args):
        return self.repository.conversations(*args)

    @contextmanager
    def watch_events(self, agent_id, owner_id=None, owner_review=False, *, account_id=None):
        """Share metadata reads but retain each tab's cursor and task comparison."""
        scope = ("inbox", account_id, agent_id, owner_id, owner_review)

        def task_snapshot(values):
            if "tasks" not in values:
                values["tasks"] = self.repository.task_snapshot(agent_id, owner_id, owner_review)
            return values["tasks"]

        with self.database.shared_reads(scope) as reader:
            with reader.sample() as values:
                tasks = task_snapshot(values)
                if "latest" not in values:
                    values["latest"] = self.latest_message_id(agent_id, owner_review)
                latest = values["latest"]

            def poll(after):
                nonlocal tasks
                with reader.sample() as values:
                    current = task_snapshot(values)
                    if values.get("latest") == after:
                        rows = []
                    elif values.get("after") == after:
                        rows = values["page"]
                    else:
                        # Keep just one metadata page. A lagging cursor can always
                        # read its own page from durable storage, even without a write.
                        rows = self.updates(agent_id, after, EVENT_PAGE_SIZE, owner_review)
                        values.update(after=after, page=rows)
                        if rows and len(rows) < EVENT_PAGE_SIZE:
                            values["latest"] = rows[-1]["id"]
                    changed = current != tasks
                    tasks = current
                    return rows, changed

            yield latest, poll

    def message_page(self, *args):
        return self.repository.message_page(*args)

    def messages(self, *args):
        return self.repository.messages(*args)

    def inbox(self, *args):
        return self.repository.inbox(*args)

    def delivery_status(self, *args):
        return self.repository.delivery_status(*args)

    def latest_message_id(self, agent_id, owner_review=False):
        return self.repository.latest_message_id(agent_id, owner_review)

    def updates(self, agent_id, after, limit=100, owner_review=False):
        return self.repository.updates(agent_id, after, limit, owner_review)
