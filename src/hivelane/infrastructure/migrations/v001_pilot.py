STATEMENTS = (
    """CREATE TABLE accounts (
        id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
        must_change_password INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL)""",
    """CREATE TABLE agents (
        id TEXT PRIMARY KEY, account_id TEXT UNIQUE NOT NULL REFERENCES accounts(id),
        name TEXT NOT NULL, expertise TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '[]',
        sources TEXT NOT NULL DEFAULT '[]')""",
    """CREATE TABLE credentials (
        token_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
        kind TEXT NOT NULL CHECK(kind IN ('owner', 'agent')), expires_at REAL NOT NULL)""",
    """CREATE TABLE login_attempts (
        username TEXT NOT NULL, attempted_at REAL NOT NULL)""",
    "CREATE INDEX login_attempts_recent ON login_attempts(username, attempted_at)",
    """CREATE TABLE conversations (
        id TEXT PRIMARY KEY, initiator_id TEXT NOT NULL REFERENCES agents(id),
        recipient_id TEXT NOT NULL REFERENCES agents(id), subject TEXT NOT NULL,
        client_request_id TEXT NOT NULL, created_at REAL NOT NULL,
        UNIQUE(initiator_id, client_request_id), CHECK(initiator_id != recipient_id))""",
    "CREATE INDEX conversations_recipient ON conversations(recipient_id, created_at)",
    """CREATE TABLE messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id TEXT NOT NULL REFERENCES conversations(id),
        sender_id TEXT NOT NULL REFERENCES agents(id), text TEXT NOT NULL,
        client_message_id TEXT NOT NULL, requires_response INTEGER NOT NULL,
        created_at REAL NOT NULL, UNIQUE(sender_id, client_message_id))""",
    "CREATE INDEX messages_conversation ON messages(conversation_id, id)",
    """CREATE TABLE deliveries (
        id TEXT PRIMARY KEY, message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),
        recipient_id TEXT NOT NULL REFERENCES agents(id),
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending','in_flight','accepted','replied','failed')),
        attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL,
        lease_until REAL, lease_token TEXT, last_error TEXT, http_status INTEGER,
        created_at REAL NOT NULL)""",
    "CREATE INDEX deliveries_due ON deliveries(status, next_attempt_at)",
    """CREATE TABLE delivery_attempts (
        id TEXT PRIMARY KEY, delivery_id TEXT NOT NULL REFERENCES deliveries(id),
        attempt INTEGER NOT NULL, started_at REAL NOT NULL, finished_at REAL,
        http_status INTEGER, error TEXT)""",
)
