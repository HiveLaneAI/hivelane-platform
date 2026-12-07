STATEMENTS = (
    "DROP TABLE google_import_requests",
    """CREATE TABLE facebook_import_requests (
       account_id TEXT PRIMARY KEY REFERENCES accounts(id), state_hash TEXT NOT NULL UNIQUE,
       include_friends INTEGER NOT NULL, expires_at REAL NOT NULL,
       consumed INTEGER NOT NULL DEFAULT 0)""",
)
