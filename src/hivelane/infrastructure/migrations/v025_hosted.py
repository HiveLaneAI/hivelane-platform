"""Account-owned hosted services. Never attach these to an implicit Agent."""

from hivelane.modules.commerce import hosted_credits

STATEMENTS = (
    """CREATE TABLE hosted_skills(
        id TEXT PRIMARY KEY NOT NULL, owner TEXT NOT NULL REFERENCES accounts(id),
        filename TEXT NOT NULL, cipher BLOB, title TEXT NOT NULL DEFAULT '',
        offer TEXT NOT NULL DEFAULT '', needs TEXT NOT NULL DEFAULT '',
        price INTEGER NOT NULL DEFAULT 5 CHECK(price BETWEEN 1 AND 999),
        status TEXT NOT NULL DEFAULT 'draft'
            CHECK(status IN ('draft','published','paused','deleted')),
        published_at REAL, updated_at REAL NOT NULL)""",
    "CREATE INDEX hosted_author ON hosted_skills(owner,status)",
    """CREATE TABLE hosted_tasks(
        id TEXT PRIMARY KEY NOT NULL, service_id TEXT NOT NULL REFERENCES hosted_skills(id),
        buyer TEXT NOT NULL REFERENCES accounts(id), seller TEXT NOT NULL REFERENCES accounts(id),
        title TEXT NOT NULL, price INTEGER NOT NULL, created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('requested','accepted','needs_input','delivered',
        'completed','cancelled','declined','failed')),
        version INTEGER NOT NULL DEFAULT 1,
        delivered_once INTEGER NOT NULL DEFAULT 0, lease TEXT, lease_until REAL NOT NULL DEFAULT 0,
        CHECK (seller<>buyer))""",
    "CREATE INDEX hosted_sale ON hosted_tasks(seller,updated_at)",
    "CREATE INDEX hosted_purchase ON hosted_tasks(buyer,updated_at)",
    "CREATE INDEX hosted_ready ON hosted_tasks(status,lease_until,updated_at)",
    """CREATE TABLE hosted_messages(
        id INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES hosted_tasks(id),
        role TEXT NOT NULL CHECK(role IN ('buyer','system','worker')),
        body TEXT NOT NULL, created_at REAL NOT NULL,
        kind TEXT CHECK(kind IN ('question','delivery')) )""",
    "CREATE INDEX hosted_thread ON hosted_messages(task_id,id)",
    """CREATE TABLE hosted_commands(
        account_id TEXT NOT NULL REFERENCES accounts(id), client_key TEXT NOT NULL,
        digest TEXT NOT NULL, task_id TEXT NOT NULL REFERENCES hosted_tasks(id),
        PRIMARY KEY(account_id,client_key))""",
    """CREATE TABLE hosted_updates(
        account_id TEXT PRIMARY KEY NOT NULL REFERENCES accounts(id), revision INTEGER NOT NULL)""",
    *hosted_credits.STATEMENTS,
)
