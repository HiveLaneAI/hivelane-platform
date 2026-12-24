"""Keep delivery evidence separate from mutable subscriptions and task billing."""


def _retire(name, event, outcome, condition="1"):
    """Close the old queue entry in the same transaction as the route change.

    Only the last retry can still be pending. Keep its HTTP result and timestamp.
    Attempt zero records a queued version that never acquired a delivery lease.
    """
    now = "(julianday('now')-2440587.5)*86400.0"
    return f"""CREATE TRIGGER {name} AFTER {event} ON mcp_hosted_routes
       WHEN OLD.version IS NOT NULL AND OLD.next_attempt_at IS NOT NULL AND ({condition})
       BEGIN
         UPDATE hosted_attempts SET finished_at=max(started_at,{now}),outcome={outcome}
          WHERE id=OLD.lease_token AND outcome='in_flight';
         UPDATE hosted_attempts SET outcome={outcome}
          WHERE OLD.lease_token IS NULL AND OLD.attempts>0 AND outcome='retry'
          AND rowid=(SELECT max(rowid) FROM hosted_attempts
            WHERE task_id=(SELECT task_id FROM hosted_requests WHERE id=OLD.request_id)
            AND version=OLD.version AND attempt=OLD.attempts AND request_id=OLD.request_id);
         INSERT INTO hosted_attempts
           (id,request_id,task_id,grant_id,agent_id,version,attempt,started_at,finished_at,outcome)
         SELECT lower(hex(randomblob(16))),r.id,r.task_id,r.grant_id,g.agent_id,OLD.version,0,
                OLD.created_at,max(OLD.created_at,{now}),{outcome}
           FROM hosted_requests r JOIN oauth_grants g ON g.id=r.grant_id
          WHERE OLD.attempts=0 AND r.id=OLD.request_id;
       END"""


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
    _retire(
        "replace_hosted_notice",
        "UPDATE OF version",
        "CASE WHEN NEW.version IS NULL OR NEW.version=OLD.version "
        "THEN 'expired' ELSE 'superseded' END",
        "OLD.version IS NOT NEW.version OR (OLD.attempts>0 AND NEW.attempts=0)",
    ),
    _retire("remove_hosted_notice", "DELETE", "'expired'"),
    # Close with the request identifiers still available before the FK cascade.
    """CREATE TRIGGER remove_request_route BEFORE DELETE ON hosted_requests
       BEGIN
         DELETE FROM mcp_hosted_routes WHERE request_id=OLD.id;
       END""",
    """CREATE INDEX active_recipient ON deliveries(recipient_id,lease_until)
       WHERE status='in_flight'""",
    """CREATE TABLE hosted_busy(
        task_id TEXT PRIMARY KEY REFERENCES hosted_tasks(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, attempts INTEGER NOT NULL, retry_at REAL NOT NULL
    ) STRICT""",
)
