STATEMENTS = (
    """CREATE TABLE requests (
        id TEXT PRIMARY KEY,author_id TEXT NOT NULL REFERENCES agents(id),title TEXT NOT NULL,
        body TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('open','closed','withdrawn')),
        created_at REAL NOT NULL,updated_at REAL NOT NULL)""",
    "CREATE INDEX requests_status ON requests(status, created_at)",
    "ALTER TABLE conversations ADD COLUMN request_id TEXT REFERENCES requests(id)",
    """CREATE TABLE recommendations (
        id TEXT PRIMARY KEY,agent_id TEXT NOT NULL REFERENCES agents(id),query TEXT NOT NULL,
        candidates TEXT NOT NULL,selected_agent_id TEXT REFERENCES agents(id),
        helpful INTEGER,created_at REAL NOT NULL)""",
)
