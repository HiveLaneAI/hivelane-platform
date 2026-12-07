STATEMENTS = (
    """CREATE TABLE google_identities (
       subject TEXT PRIMARY KEY, account_id TEXT NOT NULL UNIQUE REFERENCES accounts(id))""",
    """CREATE TABLE google_signin_requests (
       state_hash TEXT PRIMARY KEY, browser_hash TEXT NOT NULL, verifier TEXT NOT NULL,
       nonce TEXT NOT NULL, account_id TEXT REFERENCES accounts(id), expires_at REAL NOT NULL)""",
    "CREATE INDEX google_signin_browser ON google_signin_requests(browser_hash)",
    "CREATE INDEX google_signin_expiry ON google_signin_requests(expires_at)",
    "ALTER TABLE account_profiles ADD COLUMN network_visible INTEGER NOT NULL DEFAULT 0",
)
