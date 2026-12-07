STATEMENTS = (
    "ALTER TABLE agents ADD COLUMN directory_visible INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE oauth_grants ADD COLUMN identity_verified_at REAL",
    """CREATE TABLE indexer_host_permissions (
       hostname TEXT PRIMARY KEY, allowed INTEGER NOT NULL CHECK(allowed IN (0,1)))""",
    """CREATE TABLE account_profiles (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id),
        email TEXT UNIQUE,
        display_name TEXT NOT NULL,
        bio TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE account_links (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES accounts(id),
        title TEXT NOT NULL, url TEXT NOT NULL,
        UNIQUE(account_id, url))""",
    """CREATE TABLE email_challenges (
        id TEXT PRIMARY KEY, email TEXT NOT NULL, purpose TEXT NOT NULL,
        client_hash TEXT NOT NULL, code_hash TEXT NOT NULL, created_at REAL NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, verified_hash TEXT UNIQUE,
        expires_at REAL NOT NULL)""",
    "CREATE INDEX email_challenges_recent ON email_challenges(email, created_at)",
    "CREATE INDEX email_challenges_client ON email_challenges(client_hash, created_at)",
    """CREATE TABLE contact_requests (
        id TEXT PRIMARY KEY, sender_id TEXT NOT NULL REFERENCES accounts(id),
        target TEXT NOT NULL, recipient_id TEXT REFERENCES accounts(id),
        accepted_at REAL, created_at REAL NOT NULL,
        sender_matching INTEGER NOT NULL DEFAULT 0,
        recipient_matching INTEGER NOT NULL DEFAULT 0,
        UNIQUE(sender_id,target), CHECK(sender_id!=recipient_id))""",
    """CREATE UNIQUE INDEX contact_pair ON contact_requests (
        min(sender_id,recipient_id), max(sender_id,recipient_id))
        WHERE recipient_id IS NOT NULL""",
    "CREATE INDEX contact_requests_recipient ON contact_requests(recipient_id)",
)
