"""Persist MCP consent and independently revocable OAuth grants; never store raw tokens."""

STATEMENTS = (
    """CREATE TABLE oauth_clients (id TEXT PRIMARY KEY, metadata TEXT NOT NULL,
       secret_hash TEXT, created_at REAL NOT NULL)""",
    """CREATE TABLE oauth_requests (request_hash TEXT PRIMARY KEY,
       client_id TEXT NOT NULL REFERENCES oauth_clients(id), params TEXT NOT NULL,
       expires_at REAL NOT NULL, browser_hash TEXT, account_id TEXT REFERENCES accounts(id))""",
    """CREATE TABLE oauth_grants (id TEXT PRIMARY KEY,
       client_id TEXT NOT NULL REFERENCES oauth_clients(id),
       account_id TEXT NOT NULL REFERENCES accounts(id),
       agent_id TEXT NOT NULL REFERENCES agents(id),
       scopes TEXT NOT NULL, resource TEXT NOT NULL, created_at REAL NOT NULL, revoked_at REAL)""",
    "CREATE INDEX oauth_grants_owner ON oauth_grants(account_id)",
    """CREATE TABLE oauth_codes (code_hash TEXT PRIMARY KEY,
       grant_id TEXT NOT NULL REFERENCES oauth_grants(id), params TEXT NOT NULL,
       expires_at REAL NOT NULL, used_at REAL)""",
    """CREATE TABLE oauth_tokens (token_hash TEXT PRIMARY KEY,
       grant_id TEXT NOT NULL REFERENCES oauth_grants(id), kind TEXT NOT NULL
       CHECK(kind IN ('access','refresh')), scopes TEXT NOT NULL, expires_at REAL NOT NULL,
       consumed_at REAL)""",
    "CREATE INDEX oauth_tokens_grant ON oauth_tokens(grant_id)",
    """CREATE TABLE oauth_limits (bucket TEXT PRIMARY KEY,
       window INTEGER NOT NULL, count INTEGER NOT NULL)""",
)
