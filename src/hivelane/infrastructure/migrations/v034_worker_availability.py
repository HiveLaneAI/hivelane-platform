"""Retain automatic intake intent even if an event subscription is revoked."""

STATEMENTS = (
    """CREATE TABLE worker_receivers(
       agent_id TEXT PRIMARY KEY REFERENCES agents(id) ON DELETE CASCADE,
       revision TEXT, grant_id TEXT, sent_at INTEGER, received_at REAL
    ) STRICT""",
    # The grant ID is intentionally retained after deletion. Losing the grant
    # must close the route, not turn it into an unbound, manual inbox.
    """INSERT INTO worker_receivers(agent_id)
       SELECT agent_id FROM mcp_worker_routes UNION
       SELECT d.recipient_id FROM deliveries d
       JOIN messages m ON m.id=d.message_id JOIN conversations t ON t.id=m.conversation_id
       WHERE t.recipient_id=d.recipient_id AND
          (d.endpoint_key=d.recipient_id OR d.endpoint_key LIKE 'mcp-event:%')""",
    """CREATE TRIGGER remember_job_receiver AFTER INSERT ON mcp_worker_routes
       BEGIN INSERT OR IGNORE INTO worker_receivers(agent_id) VALUES(NEW.agent_id); END""",
    "CREATE INDEX worker_attempt ON delivery_attempts(delivery_id,attempt)",
    """CREATE INDEX worker_route_activity
       ON deliveries(recipient_id,endpoint_revision,created_at DESC)""",
)
