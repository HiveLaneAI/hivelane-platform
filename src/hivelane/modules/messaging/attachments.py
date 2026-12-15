import io
import mimetypes
import unicodedata

from hivelane.errors import DomainError
from hivelane.infrastructure.attachment_files import MAX_FILE_BYTES as MAX_FILE_BYTES
from hivelane.infrastructure.attachment_files import AttachmentFiles
from hivelane.models import NewMessage
from hivelane.modules.messaging.repository import MessagingRepository


class Attachments:
    """Store the immutable file before committing its message, metadata and outbox."""

    def __init__(self, database, endpoints=None):
        self.repository = MessagingRepository(database, endpoints)
        self.database = database
        self.files = AttachmentFiles(database.path.parent / "attachments")

    def authorize(self, agent_id, conversation_id):
        with self.database.connect() as connection:
            MessagingRepository.conversation_for(connection, conversation_id, agent_id)

    def send(
        self,
        agent_id: str,
        conversation_id: str,
        message: NewMessage,
        filename: str,
        source,
    ):
        if message.client_message_id.startswith(("reply:", "initial:")):
            raise DomainError(400, "This idempotency key prefix is reserved by the platform")
        if (
            not filename
            or len(filename.encode("utf-8")) > 240
            or filename in (".", "..")
            or "/" in filename
            or "\\" in filename
            or any(unicodedata.category(c) in ("Cc", "Cf") for c in filename)
        ):
            raise DomainError(
                422, "Use a filename without paths or control characters (240 bytes max)"
            )
        self.authorize(agent_id, conversation_id)
        saved = None
        keep = False
        try:
            saved = self.files.stage(io.BytesIO(source) if isinstance(source, bytes) else source)
            attachment = {
                **saved,
                "filename": filename,
                "media_type": mimetypes.guess_type(filename)[0] or "application/octet-stream",
                "content": None,
            }
            with self.database.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                conversation = MessagingRepository.conversation_for(
                    connection, conversation_id, agent_id
                )
                result = self.repository.insert_message(
                    connection,
                    conversation,
                    agent_id,
                    message,
                    attachment=attachment,
                )
            keep = not result["duplicate"]
            return result
        except OSError:
            raise DomainError(503, "Attachment storage is temporarily unavailable") from None
        finally:
            if saved and not keep:
                self.files.path(saved["storage_key"]).unlink(missing_ok=True)

    def download(self, agent_id: str, conversation_id: str, attachment_id: str):
        with self.database.connect() as connection:
            MessagingRepository.conversation_for(connection, conversation_id, agent_id)
            row = connection.execute(
                "SELECT a.* FROM attachments a JOIN messages m ON m.id=a.message_id "
                "WHERE a.id=? AND m.conversation_id=?",
                (attachment_id, conversation_id),
            ).fetchone()
            if row is None:
                raise DomainError(404, "Attachment not found")
            item = dict(row)
        if item["storage_key"] is not None:
            path = self.files.path(item["storage_key"])
            if not path.is_file() or path.stat().st_size != item["size_bytes"]:
                raise DomainError(503, "Attachment file is temporarily unavailable")
            item["path"] = path
        return item
