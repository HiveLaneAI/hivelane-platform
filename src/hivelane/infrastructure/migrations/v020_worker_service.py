"""Do not infer authority from legacy threads, even when a Worker has one listing."""

STATEMENTS = (
    "ALTER TABLE conversations ADD COLUMN service_id TEXT REFERENCES services(id)",
    "ALTER TABLE conversations ADD COLUMN service_withdrawn INTEGER NOT NULL DEFAULT 0",
    "CREATE INDEX service_threads ON conversations(service_id) WHERE service_id IS NOT NULL",
    """CREATE TRIGGER retire_service_threads AFTER UPDATE OF active ON services
       WHEN OLD.active=1 AND NEW.active=0 BEGIN
          UPDATE conversations SET service_withdrawn=1 WHERE service_id=OLD.id;
       END""",
    "ALTER TABLE deliveries ADD COLUMN requester_grant TEXT REFERENCES oauth_grants(id)",
)
