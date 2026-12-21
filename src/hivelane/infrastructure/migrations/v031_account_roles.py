"""Administrative grants use immutable account IDs. Keep the V30 operator allowlist."""

STATEMENTS = (
    """CREATE TABLE configured_administrators (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id),
        username TEXT UNIQUE NOT NULL
    ) STRICT""",
    """CREATE TABLE account_role_changes (
        id INTEGER PRIMARY KEY,
        operator_id TEXT NOT NULL REFERENCES accounts(id),
        operator_username TEXT NOT NULL,
        account_id TEXT NOT NULL REFERENCES accounts(id),
        username TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('administrator', 'member')),
        changed_at REAL NOT NULL,
        CHECK(operator_id != account_id)
    ) STRICT""",
    "CREATE INDEX role_by_account ON account_role_changes(account_id, id DESC)",
    *(
        f"""CREATE TRIGGER immutable_role_{action} BEFORE {action} ON account_role_changes
          BEGIN SELECT RAISE(ABORT,'Role changes are immutable'); END"""
        for action in ("DELETE", "UPDATE")
    ),
    """CREATE VIEW account_roles AS
       SELECT a.id AS account_id, a.username, a.must_change_password,
              coalesce(r.role,'member') AS role, coalesce(r.id,0) AS role_version
       FROM accounts a LEFT JOIN account_role_changes r
       ON r.id=(SELECT id FROM account_role_changes WHERE account_id=a.id ORDER BY id DESC LIMIT 1)
       WHERE a.username NOT LIKE '!%' AND a.username NOT LIKE '~%'
         AND a.id != 'hivelane-connection-check'""",
)
