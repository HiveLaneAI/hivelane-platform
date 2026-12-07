import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.models import NewMessage

CONNECTION_CHECK_AGENT_ID = "hivelane-connection-check"


def attachment_metadata(connection, message_id: int, conversation_id: str) -> list:
    return [
        {
            **dict(row),
            "download_path": f"/api/conversations/{conversation_id}/attachments/{row['id']}",
        }
        for row in connection.execute(
            "SELECT id,filename,media_type,size_bytes,sha256 FROM attachments WHERE message_id=?",
            (message_id,),
        )
    ]


def message_dict(row, connection=None):
    value = dict(row)
    value["requires_response"] = bool(value["requires_response"])
    value["attachments"] = (
        attachment_metadata(connection, value["id"], value["conversation_id"])
        if connection is not None
        else []
    )
    return value


class MessagingRepository:
    def __init__(self, database):
        self.database = database

    @staticmethod
    def conversation_for(connection, conversation_id: str, agent_id: str):
        row = connection.execute(
            "SELECT * FROM conversations WHERE id=? AND (initiator_id=? OR recipient_id=?)",
            (conversation_id, agent_id, agent_id),
        ).fetchone()
        if row is None:
            raise DomainError(404, "Conversation not found")
        return row

    @staticmethod
    def insert_message(
        connection,
        conversation,
        sender_id: str,
        message: NewMessage,
        in_reply_to_message_id: int | None = None,
        attachment: dict | None = None,
    ) -> dict:
        previous = connection.execute(
            "SELECT * FROM messages WHERE sender_id=? AND client_message_id=?",
            (sender_id, message.client_message_id),
        ).fetchone()
        if previous:
            files = attachment_metadata(connection, previous["id"], previous["conversation_id"])
            same_file = (
                len(files) == 1
                and all(
                    files[0][key] == attachment[key]
                    for key in ("filename", "media_type", "size_bytes", "sha256")
                )
                if attachment
                else not files
            )
            if (
                previous["conversation_id"] != conversation["id"]
                or previous["text"] != message.text
                or previous["requires_response"] != message.requires_response
                or not same_file
            ):
                raise DomainError(409, "Idempotency key already used for a different message")
            return {**message_dict(previous, connection), "duplicate": True}
        now = time.time()
        cursor = connection.execute(
            """INSERT INTO messages(conversation_id,sender_id,text,client_message_id,
               requires_response,created_at,in_reply_to_message_id) VALUES(?,?,?,?,?,?,?)""",
            (
                conversation["id"],
                sender_id,
                message.text,
                message.client_message_id,
                message.requires_response,
                now,
                in_reply_to_message_id,
            ),
        )
        recipient = (
            conversation["recipient_id"]
            if sender_id == conversation["initiator_id"]
            else conversation["initiator_id"]
        )
        if attachment:
            connection.execute(
                "INSERT INTO attachments(id,message_id,filename,media_type,size_bytes,sha256,"
                "content,storage_key) VALUES(?,?,?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    cursor.lastrowid,
                    attachment["filename"],
                    attachment["media_type"],
                    attachment["size_bytes"],
                    attachment["sha256"],
                    attachment["content"],
                    attachment["storage_key"],
                ),
            )
        if recipient != CONNECTION_CHECK_AGENT_ID:
            connection.execute(
                """INSERT INTO deliveries(id,message_id,recipient_id,next_attempt_at,created_at)
                   VALUES(?,?,?,?,?)""",
                (str(uuid4()), cursor.lastrowid, recipient, now, now),
            )
        return {
            **message_dict(
                connection.execute(
                    "SELECT * FROM messages WHERE id=?",
                    (cursor.lastrowid,),
                ).fetchone(),
                connection,
            ),
            "duplicate": False,
        }

    def conversations(self, agent_id: str, limit: int, offset: int) -> list:
        with self.database.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT c.*,g.name AS other_agent_name,"
                    "(SELECT MAX(m.id) FROM messages m WHERE "
                    "m.conversation_id=c.id) AS last_message_id FROM conversations c "
                    "JOIN agents g ON g.id=CASE WHEN c.initiator_id=? "
                    "THEN c.recipient_id ELSE c.initiator_id END "
                    "WHERE (initiator_id=? OR recipient_id=?) AND initiator_id!=? "
                    "ORDER BY last_message_id DESC,c.id LIMIT ? OFFSET ?",
                    (agent_id, agent_id, agent_id, CONNECTION_CHECK_AGENT_ID, limit, offset),
                )
            ]

    def latest_message_id(self, agent_id: str) -> int:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT COALESCE(MAX((SELECT MAX(m.id) FROM messages m WHERE "
                "m.conversation_id=c.id)),0) FROM conversations c "
                "WHERE (c.initiator_id=? OR c.recipient_id=?) AND c.initiator_id!=?",
                (agent_id, agent_id, CONNECTION_CHECK_AGENT_ID),
            ).fetchone()[0]

    def updates(self, agent_id: str, after: int, limit: int = 100) -> list:
        with self.database.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT m.id,m.conversation_id FROM messages m JOIN conversations c "
                    "ON c.id=m.conversation_id WHERE (c.initiator_id=? OR c.recipient_id=?) "
                    "AND c.initiator_id!=? AND m.id>? ORDER BY m.id LIMIT ?",
                    (agent_id, agent_id, CONNECTION_CHECK_AGENT_ID, after, limit),
                )
            ]

    def messages(self, agent_id: str, conversation_id: str, after: int, limit: int) -> list:
        with self.database.connect() as connection:
            self.conversation_for(connection, conversation_id, agent_id)
            return [
                message_dict(row, connection)
                for row in connection.execute(
                    "SELECT * FROM messages WHERE conversation_id=? AND id>? ORDER BY id LIMIT ?",
                    (conversation_id, after, limit),
                )
            ]

    def inbox(self, agent_id: str, after: int, limit: int) -> dict:
        with self.database.connect() as connection:
            rows = [
                message_dict(row, connection)
                for row in connection.execute(
                    """SELECT m.*,d.id AS request_id,d.status AS delivery_status FROM messages m
                   JOIN deliveries d ON d.message_id=m.id WHERE d.recipient_id=? AND m.id>?
                   ORDER BY m.id LIMIT ?""",
                    (agent_id, after, limit),
                )
            ]
        return {"messages": rows, "next_after": rows[-1]["id"] if rows else after}

    def delivery_status(self, agent_id: str, conversation_id: str) -> list:
        with self.database.connect() as connection:
            self.conversation_for(connection, conversation_id, agent_id)
            return [
                dict(row)
                for row in connection.execute(
                    """SELECT d.id,d.message_id,d.recipient_id,d.status,d.attempts,d.last_error,
                   d.http_status,d.next_attempt_at FROM deliveries d
                   JOIN messages m ON m.id=d.message_id WHERE m.conversation_id=?
                   ORDER BY m.id""",
                    (conversation_id,),
                )
            ]
