"""Start measuring owner logins without inferring them from surviving sessions."""

import time

STATEMENTS = (
    """CREATE TABLE login_event(
        event_id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK(kind IN ('login','registration_session')),
        method TEXT NOT NULL CHECK(method IN ('password','google','email')),
        at REAL NOT NULL CHECK(at>0)
    ) STRICT""",
    "CREATE INDEX login_window ON login_event(at,account_id)",
    "CREATE INDEX login_account_window ON login_event(account_id,at)",
)


def apply(connection):
    connection.execute(
        "INSERT INTO schema_metadata(key,value) VALUES('login_events_since',?)",
        (str(time.time()),),
    )
