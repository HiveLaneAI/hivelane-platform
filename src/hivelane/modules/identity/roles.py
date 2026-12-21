"""Instance roles. Every mutation rechecks the operator inside its write transaction."""

import time
from dataclasses import dataclass

from hivelane.errors import DomainError
from hivelane.modules.identity.service import Auth, Principal


def _end_owner_sessions(c, account_id):
    # Agents and OAuth clients cannot act as owners and keep their existing grants.
    c.execute("DELETE FROM credentials WHERE account_id=? AND kind='owner'", (account_id,))
    c.execute("DELETE FROM google_signin_requests WHERE account_id=?", (account_id,))
    c.execute(
        """DELETE FROM email_challenges WHERE purpose GLOB ?
           OR email=(SELECT email FROM account_profiles WHERE account_id=?)""",
        (f"change:{account_id}:*", account_id),
    )


def sync_administrators(database, configured):
    """Resolve existing configured users on startup and expire sessions on membership changes."""
    with database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        previous = dict(c.execute("SELECT username,account_id FROM configured_administrators"))
        for username in set(previous).union(configured):
            if username not in configured:
                _end_owner_sessions(c, previous[username])
                c.execute("DELETE FROM configured_administrators WHERE username=?", (username,))
                continue
            row = c.execute(
                "SELECT id FROM accounts WHERE username=? AND username NOT LIKE '!%'", (username,)
            ).fetchone()
            if username in previous:
                if not row or row["id"] != previous[username]:
                    raise RuntimeError(
                        "Configured administrator identity changed. Verify settings."
                    )
            elif row:
                _end_owner_sessions(c, row["id"])
                c.execute(
                    "INSERT INTO configured_administrators(account_id,username) VALUES (?,?)",
                    (row["id"], username),
                )


def is_administrator(c, account_id, configured):
    row = c.execute(
        """SELECT r.username, r.role, p.account_id AS pinned
           FROM account_roles r LEFT JOIN configured_administrators p USING(username)
           WHERE r.account_id=?""",
        (account_id,),
    ).fetchone()
    if not row:
        return False
    if row["username"] in configured:
        # A trusted operator can provision a reserved account after startup.
        return row["pinned"] is None or row["pinned"] == account_id
    return row["role"] == "administrator"


@dataclass(frozen=True)
class Administrator:
    owner: Principal
    digest: str
    configured: tuple[str, ...]

    def check(self, c):
        current = Auth.authenticate_digest(c, self.digest)
        if (
            current != self.owner
            or current.kind != "owner"
            or current.must_change_password
            or not is_administrator(c, current.account_id, self.configured)
        ):
            raise DomainError(403, "This action requires a Hivelane administrator.")

    def describe(self, account):
        configured = account["username"] in self.configured
        return dict(
            account,
            configured_admin=configured,
            role="administrator" if configured else account["role"],
            can_change_role=(
                self.owner.account_id != account["account_id"]
                and not configured
                and not account["must_change_password"]
            ),
        )

    def change(self, c, account_id, *, operator_id, username, role, role_version):
        c.execute("BEGIN IMMEDIATE")
        self.check(c)
        if not c.execute(
            "SELECT 1 FROM browser_sessions WHERE token_hash=? AND created_at>0", (self.digest,)
        ).fetchone():
            raise DomainError(403, "Sign in to the browser again to manage roles.")
        if self.owner.account_id != operator_id:
            raise DomainError(409, "Administrator changed. Reload before continuing.")
        account = c.execute(
            "SELECT * FROM account_roles WHERE account_id=?", (account_id,)
        ).fetchone()
        if not account:
            raise DomainError(404, "Account not found.")
        if account["username"] != username or account["role_version"] != role_version:
            raise DomainError(409, "Account changed. Reload before continuing.")
        # Only another active administrator may revoke a grant. Serializing the
        # check and write prevents two administrators demoting each other.
        if not self.describe(account)["can_change_role"]:
            raise DomainError(409, "This account's role cannot be changed here.")
        if role == account["role"]:
            raise DomainError(409, "This account already has that role.")
        version = c.execute(
            """INSERT INTO account_role_changes
               (operator_id,operator_username,account_id,username,role,changed_at)
               VALUES (?,?,?,?,?,?)""",
            (operator_id, self.owner.username, account_id, username, role, time.time()),
        ).lastrowid
        _end_owner_sessions(c, account_id)
        return dict(account_id=account_id, username=username, role=role, role_version=version)
