STATEMENTS = (
    "ALTER TABLE attachments RENAME TO attachments_v6",
    """CREATE TABLE attachments (
        id TEXT PRIMARY KEY,
        message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
        filename TEXT NOT NULL, media_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL CHECK(size_bytes BETWEEN 1 AND 100000000),
        sha256 TEXT NOT NULL, content BLOB, storage_key TEXT UNIQUE,
        CHECK((storage_key IS NULL AND content IS NOT NULL AND length(content)=size_bytes)
           OR (storage_key IS NOT NULL AND content IS NULL)))""",
    """INSERT INTO attachments(id,message_id,filename,media_type,size_bytes,sha256,content)
       SELECT id,message_id,filename,media_type,size_bytes,sha256,content FROM attachments_v6""",
    "DROP TABLE attachments_v6",
)
