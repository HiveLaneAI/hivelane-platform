"""Keep delivery evidence separate from mutable subscriptions and task billing."""

STATEMENTS = (
    """CREATE TABLE hosted_attempts(
        id TEXT PRIMARY KEY, request_id TEXT NOT NULL, task_id TEXT NOT NULL,
        grant_id TEXT NOT NULL,
        agent_id TEXT NOT NULL, version INTEGER NOT NULL, attempt INTEGER NOT NULL,
        started_at REAL NOT NULL, finished_at REAL, http_status INTEGER, error TEXT,
        outcome TEXT NOT NULL CHECK(outcome IN
        ('in_flight','accepted','failed','retry','superseded','expired','lease_expired'))
    ) STRICT""",
    """CREATE INDEX hosted_active_attempts ON hosted_attempts(agent_id)
       WHERE outcome='in_flight'""",
    "CREATE INDEX hosted_outcomes ON hosted_attempts(task_id,version,attempt)",
    "CREATE INDEX hosted_receipt_age ON hosted_attempts(finished_at)",
    """CREATE INDEX active_recipient ON deliveries(recipient_id,lease_until)
       WHERE status='in_flight'""",
    """CREATE TABLE hosted_busy(
        task_id TEXT PRIMARY KEY REFERENCES hosted_tasks(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, attempts INTEGER NOT NULL, retry_at REAL NOT NULL
    ) STRICT""",
)
