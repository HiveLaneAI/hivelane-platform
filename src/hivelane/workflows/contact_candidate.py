import time
from contextlib import nullcontext
from uuid import uuid4

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.models import NewConversation, NewMessage
from hivelane.modules.board.service import Board
from hivelane.modules.catalog.access import admission
from hivelane.modules.messaging import turn_billing
from hivelane.modules.messaging.service import Messaging, message_dict


class ContactCandidate:
    def __init__(self, database: Database, endpoints=None):
        self.messaging = Messaging(database, endpoints)
        self.database = database

    def create_conversation(
        self, agent_id: str, data: NewConversation, connection=None, *, requester_grant=None
    ) -> dict:
        if agent_id == data.recipient_agent_id:
            raise DomainError(400, "Choose a different agent")
        with (
            nullcontext(connection) if connection is not None else self.database.connect()
        ) as connection:
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """SELECT c.*,j.state AS job_status FROM conversations c
                   LEFT JOIN service_jobs j ON j.conversation_id=c.id
                   WHERE c.initiator_id=? AND c.client_request_id=?""",
                (agent_id, data.client_request_id),
            ).fetchone()
            if existing:
                initial = connection.execute(
                    "SELECT * FROM messages WHERE conversation_id=? ORDER BY id LIMIT 1",
                    (existing["id"],),
                ).fetchone()
                if (
                    existing["recipient_id"] != data.recipient_agent_id
                    or existing["service_id"] != data.service_id
                    or existing["subject"] != data.subject
                    or initial["text"] != data.initial_message
                    or existing["request_id"] != data.request_id
                ):
                    raise DomainError(
                        409, "Idempotency key already used for a different conversation"
                    )
                return {
                    "conversation": dict(existing),
                    "message": message_dict(initial),
                    "duplicate": True,
                }
            if not connection.execute(
                """SELECT 1 FROM agents WHERE id=? AND (active=1 OR
                   (? IS NOT NULL AND id IN (SELECT actor_id FROM web_identities)))""",
                (data.recipient_agent_id, data.request_id),
            ).fetchone():
                raise DomainError(404, "Agent not found")
            job_status = None
            if data.service_id is not None:
                if data.request_id:
                    raise DomainError(400, "Choose a listing or a board conversation")
                if not connection.execute(
                    "SELECT 1 FROM services WHERE id=? AND agent_id=? AND active=1 "
                    "AND origin='declared'",
                    (data.service_id, data.recipient_agent_id),
                ).fetchone():
                    raise DomainError(404, "Published service not found for this Worker")
                job_status = admission(connection, agent_id, data.service_id)
            if data.request_id:
                Board.check_contact(connection, data.request_id, data.recipient_agent_id)
            conversation_id = str(uuid4())
            connection.execute(
                """INSERT INTO conversations(id,initiator_id,recipient_id,subject,
                   client_request_id,created_at,request_id,service_id) VALUES (?,?,?,?,?,?,?,?)""",
                (
                    conversation_id,
                    agent_id,
                    data.recipient_agent_id,
                    data.subject,
                    data.client_request_id,
                    time.time(),
                    data.request_id,
                    data.service_id,
                ),
            )
            conversation = Messaging.conversation_for(connection, conversation_id, agent_id)
            message = self.messaging.repository.insert_message(
                connection,
                conversation,
                agent_id,
                NewMessage(
                    text=data.initial_message,
                    client_message_id=f"initial:{conversation_id}",
                ),
                requester_grant=requester_grant,
            )
            if data.service_id is not None:
                connection.execute(
                    "INSERT INTO service_jobs VALUES(?,?,?,?)",
                    (conversation_id, data.service_id, job_status, conversation["created_at"]),
                )
                turn_billing.reserve(connection, conversation, message["id"], initial=True)
                if job_status == "pending":
                    # Preserve the original binding. No attempt or worker read is
                    # allowed until the owner approves this particular request.
                    connection.execute(
                        "UPDATE deliveries SET status='inbox_only' WHERE message_id=?",
                        (message["id"],),
                    )
            return {
                "conversation": {**dict(conversation), "job_status": job_status},
                "message": message,
                "duplicate": False,
            }
