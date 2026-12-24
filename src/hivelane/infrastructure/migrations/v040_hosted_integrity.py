"""Forward-only audit trail, targeted workspace invalidation and bounded lookups."""

STATEMENTS = (
    """CREATE INDEX hosted_pending_by_task ON hosted_requests(task_id,expires_at DESC,id)
       WHERE status='pending'""",
    "CREATE INDEX oauth_limit_expiry ON oauth_limits(window)",
    """CREATE TRIGGER notify_revoked_buyer BEFORE UPDATE OF revoked_at ON oauth_grants
       WHEN OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL AND EXISTS(
           SELECT 1 FROM hosted_requests WHERE grant_id=NEW.id AND task_id IS NOT NULL
           AND status IN ('approved','pending'))
       BEGIN
          INSERT INTO hosted_updates VALUES(NEW.account_id,1)
          ON CONFLICT(account_id) DO UPDATE SET revision=revision+1;
       END""",
    """CREATE TABLE hosted_decisions(
        id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES hosted_tasks(id),
        request_id TEXT NOT NULL, source TEXT NOT NULL CHECK(source IN
        ('owner','automatic','budget','reject')), budget_revision INTEGER NOT NULL,
        ceiling INTEGER, automatic INTEGER, price INTEGER NOT NULL, decided_at REAL NOT NULL,
        UNIQUE(request_id,source,budget_revision)
    ) STRICT""",
)
