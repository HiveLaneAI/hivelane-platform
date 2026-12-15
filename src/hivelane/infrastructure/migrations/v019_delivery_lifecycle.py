"""Preserve history without guessing which endpoint an old event was meant for."""

STATEMENTS = (
    """CREATE TABLE deliveries_v19 (
        id TEXT PRIMARY KEY, message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
        recipient_id TEXT NOT NULL REFERENCES agents(id),
        status TEXT NOT NULL CHECK(status IN
            ('inbox_only','pending','in_flight','accepted','replied','failed','expired')),
        attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL,
        lease_until REAL, lease_token TEXT, last_error TEXT, http_status INTEGER,
        created_at REAL NOT NULL, endpoint_key TEXT, endpoint_revision TEXT, reply_grant TEXT,
        worker_started_at REAL, worker_failed_at REAL, failure_code TEXT)""",
    """INSERT INTO deliveries_v19
        (id,message_id,recipient_id,status,attempts,next_attempt_at,last_error,http_status,created_at)
        SELECT id,message_id,recipient_id,
          CASE WHEN status IN ('pending','in_flight') THEN 'expired' ELSE status END,
          attempts,next_attempt_at,
          CASE WHEN status IN ('pending','in_flight') THEN
               COALESCE(last_error,'unbound_legacy_event')
               ELSE last_error END,
          http_status,created_at FROM deliveries""",
    """UPDATE delivery_attempts SET finished_at=unixepoch(),error='interrupted_during_upgrade'
        WHERE finished_at IS NULL AND delivery_id IN
        (SELECT id FROM deliveries WHERE status='in_flight')""",
    "DROP TABLE deliveries",
    "ALTER TABLE deliveries_v19 RENAME TO deliveries",
    "CREATE INDEX deliveries_due ON deliveries(status,next_attempt_at)",
    """CREATE INDEX IF NOT EXISTS replies_by_message ON messages(in_reply_to_message_id)
       WHERE in_reply_to_message_id IS NOT NULL""",
)
