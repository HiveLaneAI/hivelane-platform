"""One verified callback and one coalescing update per original hosted order.

A buyer can subscribe while the first request is still awaiting approval.
Nothing is backfilled and no task content or callback secret enters the queue.
"""

STATEMENTS = (
    """CREATE TABLE mcp_hosted_routes(
        request_id TEXT PRIMARY KEY REFERENCES hosted_requests(id) ON DELETE CASCADE,
        subscription_id TEXT UNIQUE, revision TEXT, sealed_target BLOB,
        verified_at REAL, expires_at REAL, previous_key BLOB, rotate_until REAL,
        beta INTEGER NOT NULL DEFAULT 0, generation INTEGER NOT NULL DEFAULT 0,
        version INTEGER, created_at REAL, next_attempt_at REAL,
        attempts INTEGER NOT NULL DEFAULT 0, lease_token TEXT,
        CHECK((subscription_id IS NULL)=(sealed_target IS NULL))
    ) STRICT""",
    """CREATE INDEX mcp_hosted_ready ON mcp_hosted_routes(next_attempt_at)
       WHERE next_attempt_at IS NOT NULL""",
    """CREATE INDEX mcp_hosted_expiry ON mcp_hosted_routes(expires_at)
       WHERE expires_at IS NOT NULL""",
    """CREATE TRIGGER clear_hosted_route AFTER UPDATE OF expires_at ON mcp_hosted_routes
       WHEN NEW.expires_at=0
       BEGIN
         UPDATE mcp_hosted_routes SET subscription_id=NULL,revision=NULL,sealed_target=NULL,
            verified_at=NULL,expires_at=NULL,previous_key=NULL,rotate_until=NULL,
            version=NULL,created_at=NULL,next_attempt_at=NULL,attempts=0,lease_token=NULL,
            generation=generation+1 WHERE request_id=NEW.request_id;
       END""",
    """CREATE TRIGGER revoke_hosted_route AFTER UPDATE ON oauth_grants
       WHEN NEW.revoked_at IS NOT NULL OR NEW.setup_purpose NOT IN ('requester','both')
            OR NEW.manage_reply_notifications=0
       BEGIN
         DELETE FROM mcp_hosted_routes WHERE request_id IN
            (SELECT id FROM hosted_requests WHERE grant_id=NEW.id);
       END""",
    """CREATE TRIGGER retire_hosted_route AFTER UPDATE OF active ON agents
       WHEN NEW.active=0
       BEGIN
         DELETE FROM mcp_hosted_routes WHERE request_id IN
            (SELECT r.id FROM hosted_requests r JOIN oauth_grants g ON g.id=r.grant_id
             WHERE g.agent_id=NEW.id);
       END""",
    """CREATE TRIGGER stop_hosted_route AFTER UPDATE OF status ON hosted_requests
       WHEN NEW.action='request' AND NEW.status IN ('rejected','expired')
       BEGIN
         DELETE FROM mcp_hosted_routes WHERE request_id=NEW.id;
       END""",
    """CREATE TRIGGER close_hosted_route AFTER UPDATE OF status ON hosted_tasks
       WHEN NEW.status IN ('cancelled','completed')
       BEGIN
         DELETE FROM mcp_hosted_routes WHERE request_id=(
             SELECT id FROM hosted_requests WHERE task_id=NEW.id
             AND action='request' AND status='approved'
         );
       END""",
    """CREATE TRIGGER approved_hosted_event AFTER UPDATE OF status ON hosted_requests
       WHEN OLD.status='pending' AND NEW.status='approved'
       BEGIN
         UPDATE mcp_hosted_routes SET
            version=(SELECT version FROM hosted_tasks WHERE id=NEW.task_id),
            created_at=(SELECT updated_at FROM hosted_tasks WHERE id=NEW.task_id),
            next_attempt_at=0, attempts=0, lease_token=NULL
         WHERE subscription_id IS NOT NULL AND request_id=(
             SELECT id FROM hosted_requests WHERE task_id=NEW.task_id AND grant_id=NEW.grant_id
             AND action='request' AND status='approved'
         );
       END""",
    """CREATE TRIGGER reply_hosted_event AFTER UPDATE OF status ON hosted_tasks
       WHEN NEW.status IN ('needs_input','delivered','failed','declined')
            AND OLD.version!=NEW.version
       BEGIN
         UPDATE mcp_hosted_routes SET version=NEW.version,created_at=NEW.updated_at,
             next_attempt_at=0, attempts=0, lease_token=NULL
         WHERE subscription_id IS NOT NULL AND request_id=(
             SELECT id FROM hosted_requests WHERE task_id=NEW.id
             AND action='request' AND status='approved'
         );
       END""",
)
