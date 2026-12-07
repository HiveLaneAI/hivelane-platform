"""Owner opt-ins for automatic connector sync. Existing accounts start without preferences."""

STATEMENTS = [
    """CREATE TABLE connector_sync_settings (
        account_id TEXT NOT NULL REFERENCES accounts(id),
        provider TEXT NOT NULL,
        connection_id TEXT NOT NULL UNIQUE REFERENCES source_connections(id),
        enabled INTEGER NOT NULL,
        queued INTEGER NOT NULL,
        claim TEXT,
        retry_at REAL NOT NULL DEFAULT 0,
        synced_at REAL,
        PRIMARY KEY(account_id, provider)
    )""",
    "CREATE INDEX connector_sync_queue ON connector_sync_settings(retry_at) WHERE queued=1",
]
