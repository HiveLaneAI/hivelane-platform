from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.models import NewMessage
from hivelane.modules.messaging.repository import CONNECTION_CHECK_AGENT_ID, MessagingRepository
from hivelane.modules.messaging.repository import message_dict as message_dict


class Messaging:
    def __init__(self, database: Database):
        self.database = database
        self.repository = MessagingRepository(database)

    def send_message(self, agent_id: str, conversation_id: str, data: NewMessage) -> dict:
        if data.client_message_id.startswith(("reply:", "initial:")):
            raise DomainError(400, "This idempotency key prefix is reserved by the platform")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            conversation = self.conversation_for(connection, conversation_id, agent_id)
            return self.insert_message(connection, conversation, agent_id, data)

    def reply(self, agent_id: str, request_id: str, result: str) -> dict:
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
            message = self.insert_message(
                connection,
                conversation,
                agent_id,
                NewMessage(
                    text=result,
                    client_message_id=f"reply:{request_id}",
                    requires_response=False,
                ),
                in_reply_to_message_id=event["message_id"],
            )
            connection.execute(
                "UPDATE deliveries SET status='replied',lease_token=NULL,"
                "lease_until=NULL,last_error=NULL "
                "WHERE id=?",
                (request_id,),
            )
            return message

    conversation_for = staticmethod(MessagingRepository.conversation_for)
    insert_message = staticmethod(MessagingRepository.insert_message)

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
