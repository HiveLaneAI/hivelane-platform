STATEMENTS = (
    """CREATE TABLE attachments (
        id TEXT PRIMARY KEY,
        message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
        filename TEXT NOT NULL, media_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL CHECK(size_bytes BETWEEN 1 AND 5242880),
        sha256 TEXT NOT NULL,
        content BLOB NOT NULL CHECK(length(content)=size_bytes))""",
)
