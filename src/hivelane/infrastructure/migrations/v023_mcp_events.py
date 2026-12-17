"""A task may reserve its replies for a single authenticated host subscription.

An empty reservation is deliberately retained on expiry. A disconnected chat
must never silently fall back to another Bot's Agent-wide reply Routine.
"""

STATEMENTS = (
    """CREATE TABLE mcp_reply_routes (
        conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
        grant_id TEXT NOT NULL REFERENCES oauth_grants(id),
        subscription_id TEXT UNIQUE, revision TEXT,
        sealed_target BLOB, target_hash TEXT, verified_at REAL, expires_at REAL,
        previous_key BLOB, rotate_until REAL,
        beta INTEGER NOT NULL DEFAULT 0, generation INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX mcp_reply_grant ON mcp_reply_routes(grant_id,expires_at)",
    "CREATE INDEX mcp_reply_expiry ON mcp_reply_routes(expires_at)",
    """CREATE INDEX mcp_reply_rotating ON mcp_reply_routes(rotate_until)
        WHERE rotate_until IS NOT NULL""",
    """CREATE TRIGGER revoke_event_target AFTER UPDATE ON oauth_grants
       WHEN NEW.revoked_at IS NOT NULL OR NEW.setup_purpose='worker'
            OR NEW.manage_reply_notifications=0
       BEGIN
         UPDATE mcp_reply_routes SET expires_at=0 WHERE grant_id=NEW.id;
       END""",
    """CREATE TRIGGER close_event_target AFTER UPDATE OF state ON service_jobs
       WHEN NEW.state IN ('completed','declined')
       BEGIN
         UPDATE mcp_reply_routes SET expires_at=0 WHERE conversation_id=NEW.conversation_id;
       END""",
    """CREATE TRIGGER withdraw_event_target AFTER UPDATE OF service_withdrawn ON conversations
       WHEN NEW.service_withdrawn=1
       BEGIN
         UPDATE mcp_reply_routes SET expires_at=0 WHERE conversation_id=NEW.id;
       END""",
    """CREATE TRIGGER clear_event_target AFTER UPDATE OF expires_at ON mcp_reply_routes
       WHEN NEW.expires_at=0
       BEGIN
         UPDATE mcp_reply_routes SET subscription_id=NULL, revision=NULL, sealed_target=NULL,
             previous_key=NULL, rotate_until=NULL, expires_at=NULL, verified_at=NULL,
             target_hash=NULL, generation=generation+1
         WHERE conversation_id=NEW.conversation_id;
       END""",
)
