import time

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.models import NewMessage
from hivelane.modules.messaging.repository import CONNECTION_CHECK_AGENT_ID, MessagingRepository
from hivelane.modules.messaging.repository import message_dict as message_dict


class Messaging:
    def __init__(self, database: Database, endpoints=None):
        self.database = database
        self.repository = MessagingRepository(database, endpoints)

    def send_message(
        self, agent_id: str, conversation_id: str, data: NewMessage, *, requester_grant=None
    ) -> dict:
        if data.client_message_id.startswith(("reply:", "initial:")):
            raise DomainError(400, "This idempotency key prefix is reserved by the platform")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            conversation = self.conversation_for(connection, conversation_id, agent_id)
            return self.repository.insert_message(
                connection, conversation, agent_id, data, requester_grant=requester_grant
            )

    def progress(self, agent_id, report):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            event = c.execute(
                """SELECT d.status,d.attempts,d.worker_started_at,d.worker_failed_at,d.failure_code,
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
            c.execute(
                """UPDATE deliveries SET worker_started_at=COALESCE(worker_started_at,?),
                   worker_failed_at=COALESCE(worker_failed_at,?),failure_code=?,
                   status=CASE WHEN status='pending' THEN 'failed' ELSE status END
                   WHERE id=?""",
                (
                    None if failed else now,
                    now if failed else None,
                    report.reason,
                    report.request_id,
                ),
            )
            return {"request_id": report.request_id, "execution_status": report.status}

    def reply(self, agent_id: str, request_id: str, result: str, *, requester_grant=None) -> dict:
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
            )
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

    def messages(self, *args):
        return self.repository.messages(*args)

    def inbox(self, *args):
        return self.repository.inbox(*args)

    def delivery_status(self, *args):
        return self.repository.delivery_status(*args)

    def latest_message_id(self, agent_id):
        return self.repository.latest_message_id(agent_id)

    def updates(self, agent_id, after, limit=100):
        return self.repository.updates(agent_id, after, limit)
