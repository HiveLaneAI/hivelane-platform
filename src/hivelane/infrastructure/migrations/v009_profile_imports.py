STATEMENTS = (
    """CREATE TABLE profile_imports (
       account_id TEXT NOT NULL REFERENCES accounts(id), provider TEXT NOT NULL,
       payload TEXT NOT NULL, imported_at REAL NOT NULL, PRIMARY KEY(account_id,provider))""",
    """CREATE TABLE google_import_requests (
       account_id TEXT PRIMARY KEY REFERENCES accounts(id), state_hash TEXT NOT NULL UNIQUE,
       verifier TEXT NOT NULL, include_contacts INTEGER NOT NULL, expires_at REAL NOT NULL,
       consumed INTEGER NOT NULL DEFAULT 0)""",
)
