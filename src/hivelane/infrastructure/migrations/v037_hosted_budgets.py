"""No previous Web order or MCP approval implicitly authorizes automated spending."""

STATEMENTS = (
    """CREATE TABLE hosted_budgets(
        task_id TEXT PRIMARY KEY REFERENCES hosted_tasks(id),
        request_id TEXT NOT NULL UNIQUE REFERENCES hosted_requests(id) ON DELETE CASCADE,
        ceiling INTEGER NOT NULL CHECK(ceiling BETWEEN 1 AND 999),
        automatic INTEGER NOT NULL CHECK(automatic IN (0,1)),
        revision INTEGER NOT NULL CHECK(revision > 0),
        confirmed_message INTEGER NOT NULL DEFAULT 0,
        terms TEXT NOT NULL
    ) STRICT""",
)
