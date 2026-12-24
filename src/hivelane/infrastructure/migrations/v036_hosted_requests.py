"""Owner decisions and task-specific authorizations for hosted MCP buyers."""

STATEMENTS = (
    """CREATE TABLE hosted_requests(
       id TEXT PRIMARY KEY,
       grant_id TEXT NOT NULL REFERENCES oauth_grants(id),
       client_key TEXT NOT NULL,
       digest TEXT NOT NULL,
       service_id TEXT NOT NULL REFERENCES hosted_skills(id),
       task_id TEXT REFERENCES hosted_tasks(id),
       action TEXT NOT NULL CHECK(action IN ('request','reply','revise')),
       price INTEGER NOT NULL CHECK(price=1),
       sealed BLOB,
       status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','expired')),
       expires_at REAL NOT NULL,
       reviewed_at REAL,
       UNIQUE(grant_id,client_key),
       CHECK((status='pending')=(sealed IS NOT NULL)),
       CHECK(task_id IS NOT NULL OR (action='request' AND status!='approved'))
    ) STRICT""",
    """CREATE UNIQUE INDEX hosted_authorization ON hosted_requests(task_id)
       WHERE action='request' AND status='approved'""",
    """CREATE INDEX pending_hosted_requests ON hosted_requests(expires_at)
       WHERE status='pending'""",
    """CREATE TRIGGER revoke_hosted_requests AFTER UPDATE OF revoked_at ON oauth_grants
       WHEN NEW.revoked_at IS NOT NULL BEGIN
          UPDATE hosted_requests SET status='rejected',sealed=NULL
          WHERE grant_id=NEW.id AND status='pending';
       END""",
)
