"""Existing published Skills retain their audience and task history."""

STATEMENTS = (
    """ALTER TABLE hosted_skills ADD COLUMN audience TEXT DEFAULT 'everyone'
       CHECK(audience IS NOT NULL OR status IN ('draft','deleted'))
       CHECK(audience IN ('friends','extended','everyone'))""",
    "UPDATE hosted_skills SET audience=NULL WHERE status='draft'",
    """CREATE TABLE hosted_reviews (
        service_id TEXT NOT NULL REFERENCES hosted_skills(id),
        reviewer TEXT NOT NULL REFERENCES accounts(id),
        stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5),
        comment TEXT NOT NULL CHECK(length(comment)<=1000),
        updated_at REAL NOT NULL,
        PRIMARY KEY(service_id,reviewer)
    ) STRICT""",
    "CREATE INDEX hosted_review_recent ON hosted_reviews(service_id,updated_at DESC)",
    "CREATE INDEX hosted_service_tasks ON hosted_tasks(service_id,buyer)",
    "CREATE INDEX hosted_task_receipts ON hosted_commands(task_id,account_id)",
)
