"""Provider-declared runtime details and public reviews of Agent work."""

STATEMENTS = (
    """CREATE TABLE specialist_runtime (
        agent_id TEXT PRIMARY KEY REFERENCES agents(id),
        model TEXT NOT NULL DEFAULT '' CHECK(length(model)<=100),
        harness TEXT NOT NULL DEFAULT '' CHECK(length(harness)<=100)
    ) STRICT""",
    """CREATE TABLE specialist_reviews (
        agent_id TEXT NOT NULL REFERENCES agents(id),
        reviewer TEXT NOT NULL REFERENCES accounts(id),
        stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5),
        comment TEXT NOT NULL CHECK(length(comment)<=1000),
        updated_at REAL NOT NULL,
        PRIMARY KEY(agent_id,reviewer)
    ) STRICT""",
    "CREATE INDEX specialist_recent ON specialist_reviews(agent_id,updated_at DESC)",
)
