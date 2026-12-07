STATEMENTS = (
    """CREATE TABLE google_import_requests (
       account_id TEXT PRIMARY KEY REFERENCES accounts(id), state_hash TEXT NOT NULL UNIQUE,
       verifier TEXT NOT NULL, include_contacts INTEGER NOT NULL, expires_at REAL NOT NULL,
       consumed INTEGER NOT NULL DEFAULT 0)""",
    """ALTER TABLE account_profiles ADD COLUMN contact_discoverable INTEGER
       NOT NULL DEFAULT 0 CHECK(contact_discoverable IN (0,1))""",
    """CREATE INDEX account_profiles_discoverable ON account_profiles(email)
       WHERE contact_discoverable=1 AND email IS NOT NULL""",
)
