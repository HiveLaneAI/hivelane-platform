import hashlib
import io

import pytest

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.infrastructure import migrations
from hivelane.infrastructure.attachment_files import FILE_CHUNK_BYTES, AttachmentFiles
from hivelane.modules.messaging.attachments import Attachments


def test_schema_6_blob_survives_upgrade_with_same_identity_and_bytes(tmp_path, monkeypatch):
    database = Database(tmp_path / "data" / "hivelane.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:6])
        database.initialize()
    a, b = "blob-a", "blob-b"
    # Seed historical rows with their original schema, independently of current writes.
    cid, mid = "legacy-thread", 7
    with database.connect() as c:
        for name in (a, b):
            c.execute(
                "INSERT INTO accounts(id,username,password_hash,created_at) VALUES(?,?,'stub',1)",
                (name, name),
            )
            c.execute("INSERT INTO agents(id,account_id,name) VALUES(?,?,?)", (name, name, name))
        c.execute(
            """INSERT INTO conversations(id,initiator_id,recipient_id,subject,
            client_request_id,created_at) VALUES(?,?,?,'Existing attachment','legacy-file',1)""",
            (cid, a, b),
        )
        c.execute(
            """INSERT INTO messages(id,conversation_id,sender_id,text,client_message_id,
            requires_response,created_at) VALUES(?,?,?,'Saved before upgrade','legacy',1,1)""",
            (mid, cid, a),
        )
        c.execute(
            """INSERT INTO deliveries(id,message_id,recipient_id,next_attempt_at,created_at)
            VALUES('legacy',?,?,1,1)""",
            (mid, b),
        )
    content = b"Existing version-6 private file bytes"
    with database.connect() as c:
        c.execute(
            "INSERT INTO attachments VALUES (?,?,?,?,?,?,?)",
            (
                "stable-file-id",
                mid,
                "existing.pptx",
                "application/octet-stream",
                len(content),
                hashlib.sha256(content).hexdigest(),
                content,
            ),
        )
    database.initialize()
    database.initialize()
    item = Attachments(database).download(b, cid, "stable-file-id")
    assert item["content"] == content and item["storage_key"] is None
    assert item["filename"] == "existing.pptx"
    with database.connect() as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1


def test_storage_reads_bounded_chunks_and_removes_partial_oversize_files(tmp_path, monkeypatch):
    size = FILE_CHUNK_BYTES * 2 + 17
    content = b"z" * size

    class BoundedSource(io.BytesIO):
        def read(self, maximum=-1):
            assert 0 < maximum <= FILE_CHUNK_BYTES
            return super().read(maximum)

    storage = AttachmentFiles(tmp_path / "files")
    monkeypatch.setattr("hivelane.infrastructure.attachment_files.MAX_FILE_BYTES", size)
    stored = storage.stage(BoundedSource(content))
    assert stored["size_bytes"] == size
    assert stored["sha256"] == hashlib.sha256(content).hexdigest()
    assert storage.path(stored["storage_key"]).stat().st_mode & 0o077 == 0
    with pytest.raises(DomainError) as error:
        storage.stage(BoundedSource(content + b"x"))
    assert error.value.status_code == 413
    assert len(list(storage.directory.iterdir())) == 1
