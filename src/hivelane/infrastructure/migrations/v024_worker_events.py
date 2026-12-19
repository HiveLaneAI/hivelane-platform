"""One host can receive new jobs for an Agent, independently of task replies."""

STATEMENTS = (
    # An unsubscribe can arrive before the first verification callback returns.
    """CREATE TABLE mcp_worker_stops (
        grant_id TEXT PRIMARY KEY REFERENCES oauth_grants(id) ON DELETE CASCADE,
        generation INTEGER NOT NULL
    )""",
    """CREATE TABLE mcp_worker_routes (
        agent_id TEXT PRIMARY KEY REFERENCES agents(id) ON DELETE CASCADE,
        grant_id TEXT NOT NULL REFERENCES oauth_grants(id) ON DELETE CASCADE,
        subscription_id TEXT UNIQUE NOT NULL, revision TEXT NOT NULL,
        sealed_target BLOB, verified_at REAL NOT NULL, expires_at REAL NOT NULL,
        previous_key BLOB, rotate_until REAL,
        beta INTEGER NOT NULL, generation TEXT NOT NULL
    )""",
    "CREATE INDEX mcp_worker_expiry ON mcp_worker_routes(expires_at)",
    """CREATE TRIGGER revoke_worker_events AFTER UPDATE ON oauth_grants
       WHEN NEW.revoked_at IS NOT NULL OR NEW.setup_purpose NOT IN ('worker','both')
       BEGIN
         DELETE FROM mcp_worker_routes WHERE grant_id=NEW.id;
       END""",
    """CREATE TRIGGER retire_worker_events AFTER UPDATE OF active ON agents
       WHEN NEW.active=0
       BEGIN
         DELETE FROM mcp_worker_routes WHERE agent_id=NEW.id;
       END""",
)
