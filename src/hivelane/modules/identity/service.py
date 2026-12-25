import secrets
import time
from dataclasses import dataclass
from threading import BoundedSemaphore

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.modules.identity import login_events
from hivelane.security import DUMMY_PASSWORD, PASSWORDS, token_digest

# Bound memory-intensive password checks per process independently of SQLite.
_LOGIN_CHECKS = BoundedSemaphore(2)


@dataclass(frozen=True)
class Principal:
    account_id: str
    agent_id: str | None
    username: str
    kind: str
    must_change_password: bool


class Auth:
    def __init__(self, database: Database):
        self.database = database

    @staticmethod
    def issue(connection, account_id: str, kind: str, agent_id: str | None = None) -> dict:
        if agent_id is None:
            agent_id = connection.execute(
                "SELECT default_agent_id FROM accounts WHERE id=?", (account_id,)
            ).fetchone()[0]
        if kind == "agent" and agent_id is None:
            raise DomainError(409, "Select an agent before issuing a token")
        token = secrets.token_urlsafe(32)
        expires = time.time() + (43200 if kind == "owner" else 30 * 86400)
        connection.execute(
            "INSERT INTO credentials(token_hash,account_id,kind,expires_at,agent_id) "
            "VALUES(?,?,?,?,?)",
            (token_digest(token), account_id, kind, expires, agent_id),
        )
        return {"access_token": token, "token_type": "bearer", "expires_at": expires, "kind": kind}

    @classmethod
    def start_session(cls, connection, account_id, *, method, registered=False):
        """A fresh owner sign-in or sign-up, excluding credential rotation."""
        session = cls.issue(connection, account_id, "owner")
        login_events.record(connection, account_id, method, registered=registered)
        return session

    def login(self, username: str, password: str, *, for_consent=False) -> dict:
        # Count in-flight attempts, including unknown usernames. If the process
        # stops before verification, this reservation ages out like a failure.
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = time.time()
            connection.execute("DELETE FROM login_attempts WHERE attempted_at<?", (now - 300,))
            count = connection.execute(
                "SELECT COUNT(*) FROM login_attempts WHERE username=?", (username,)
            ).fetchone()[0]
            if count >= 5:
                raise DomainError(429, "Too many login attempts. Try again in five minutes.")
            slot = connection.execute(
                "INSERT INTO login_attempts VALUES(?,?)", (username, now)
            ).lastrowid
            account = connection.execute(
                "SELECT id,password_hash FROM accounts WHERE username=?", (username,)
            ).fetchone()

        with _LOGIN_CHECKS:
            valid = PASSWORDS.verify(
                password, account["password_hash"] if account else DUMMY_PASSWORD
            )
        if not valid or account is None:
            raise DomainError(401, "Incorrect username or password")

        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # A rename, closure or password change may have won the race.
            current = connection.execute(
                """SELECT must_change_password FROM accounts
                   WHERE id=? AND username=? AND password_hash=?""",
                (account["id"], username, account["password_hash"]),
            ).fetchone()
            if current is None:
                raise DomainError(401, "Incorrect username or password")
            self.mark_password(connection, account["id"])
            # Preserve failures admitted after this login, even when an earlier
            # successful login has already cleared rows and SQLite reused rowids.
            connection.execute(
                "DELETE FROM login_attempts WHERE username=? AND rowid<=? AND attempted_at<=?",
                (username, slot, now),
            )
            # The short-lived OAuth credential is only an intermediate check.
            # Its successful login is recorded when the browser ticket is bound.
            session = (
                self.issue(connection, account["id"], "owner")
                if for_consent
                else self.start_session(connection, account["id"], method="password")
            )
            return {
                **session,
                "must_change_password": bool(current["must_change_password"]),
            }

    def authenticate(self, token: str) -> Principal:
        with self.database.connect() as connection:
            return self.authenticate_digest(connection, token_digest(token))

    @staticmethod
    def authenticate_digest(connection, digest: str) -> Principal:
        """Apply the same live credential checks inside an existing transaction."""
        row = connection.execute(
            """SELECT c.account_id,c.kind,a.username,a.must_change_password,c.agent_id
               FROM credentials c JOIN accounts a ON a.id=c.account_id
               LEFT JOIN agents g ON g.id=c.agent_id WHERE c.token_hash=? AND c.expires_at>?
               AND (c.agent_id IS NULL OR (g.account_id=c.account_id AND g.active=1))""",
            (digest, time.time()),
        ).fetchone()
        if row is None:
            raise DomainError(401, "Invalid or expired token")
        return Principal(**{**dict(row), "must_change_password": bool(row["must_change_password"])})

    @classmethod
    def require_owner_session(cls, connection, account_id: str, token: str) -> None:
        """Call after BEGIN IMMEDIATE, before issuing a credential or binding consent.

        The request was authenticated on an earlier snapshot. A password change, logout or
        session revocation may have committed while it waited for the write lock.
        """
        current = cls.authenticate_digest(connection, token_digest(token))
        if (
            current.kind != "owner"
            or current.account_id != account_id
            or current.must_change_password
        ):
            raise DomainError(401, "Sign in again to continue.")

    def change_password(self, principal: Principal, current: str, new: str) -> dict:
        if current == new:
            raise DomainError(400, "The new password must differ from the current password")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT password_hash FROM accounts WHERE id=?",
                (principal.account_id,),
            ).fetchone()
            if not PASSWORDS.verify(current, row["password_hash"]):
                raise DomainError(401, "Incorrect current password")
            return self.replace_password(connection, principal.account_id, new)

    @staticmethod
    def mark_password(connection, account_id):
        connection.execute(
            """INSERT INTO account_preferences(account_id,password_set) VALUES (?,1)
               ON CONFLICT(account_id) DO UPDATE SET password_set=1""",
            (account_id,),
        )

    @staticmethod
    def revoke_all(connection, account_id):
        connection.execute("DELETE FROM credentials WHERE account_id=?", (account_id,))
        connection.execute(
            "UPDATE oauth_grants SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
            (time.time(), account_id),
        )
        connection.execute("DELETE FROM oauth_requests WHERE account_id=?", (account_id,))
        connection.execute("DELETE FROM google_signin_requests WHERE account_id=?", (account_id,))

    @classmethod
    def replace_password(cls, connection, account_id, new):
        connection.execute(
            "UPDATE accounts SET password_hash=?,must_change_password=0 WHERE id=?",
            (PASSWORDS.hash(new), account_id),
        )
        cls.mark_password(connection, account_id)
        cls.revoke_all(connection, account_id)
        return cls.issue(connection, account_id, "owner")

    def rotate_agent_token(self, principal: Principal, token: str) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self.require_owner_session(connection, principal.account_id, token)
            connection.execute(
                "DELETE FROM credentials WHERE account_id=? AND kind='agent' AND agent_id=?",
                (principal.account_id, principal.agent_id),
            )
            return self.issue(connection, principal.account_id, "agent", principal.agent_id)

    def logout(self, token: str) -> None:
        with self.database.connect() as connection:
            connection.execute("DELETE FROM credentials WHERE token_hash=?", (token_digest(token),))

    def select_agent(self, principal, agent_id, token):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self.require_owner_session(c, principal.account_id, token)
            if not c.execute(
                "SELECT 1 FROM agents WHERE id=? AND account_id=? AND active=1",
                (agent_id, principal.account_id),
            ).fetchone():
                raise DomainError(404, "Owned agent not found")
            return self.issue(c, principal.account_id, "owner", agent_id)

    def organizations(self, account_id):
        with self.database.connect() as c:
            return [
                dict(row)
                for row in c.execute(
                    "SELECT o.*,m.role FROM organizations o JOIN organization_members m "
                    "ON m.organization_id=o.id WHERE m.account_id=?",
                    (account_id,),
                )
            ]

    def create_organization(self, account_id, name):
        from uuid import uuid4

        identifier = str(uuid4())
        with self.database.connect() as c:
            c.execute("INSERT INTO organizations VALUES (?,?,?)", (identifier, name, account_id))
            c.execute(
                "INSERT INTO organization_members VALUES (?,?,'owner')", (identifier, account_id)
            )
        return {"id": identifier, "name": name}

    def add_member(self, account_id, organization_id, username):
        with self.database.connect() as c:
            if not c.execute(
                "SELECT 1 FROM organizations WHERE id=? AND owner_account_id=?",
                (organization_id, account_id),
            ).fetchone():
                raise DomainError(404, "Owned organization not found")
            member = c.execute("SELECT id FROM accounts WHERE username=?", (username,)).fetchone()
            if not member:
                raise DomainError(404, "Account not found")
            c.execute(
                "INSERT OR IGNORE INTO organization_members VALUES (?,?,'member')",
                (organization_id, member["id"]),
            )
        return {"recorded": True}
