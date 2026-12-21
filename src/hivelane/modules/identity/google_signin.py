import re
import secrets
import time

from hivelane.errors import DomainError
from hivelane.modules.identity.members import create_member
from hivelane.modules.identity.roles import is_administrator
from hivelane.modules.identity.service import Auth
from hivelane.security import token_digest

STATE_SECONDS = 600


class GoogleSignIn:
    def __init__(self, database, provider):
        self.database = database
        self.provider = provider

    @property
    def enabled(self):
        return self.provider.enabled and self.provider.settings.google_signin_enabled

    def require_enabled(self):
        if not self.enabled:
            raise DomainError(503, "Google sign-in is unavailable. Use another sign-in option.")

    def start(self, browser_key, account_id):
        self.require_enabled()
        state = "sso_" + secrets.token_urlsafe(32)
        verifier, nonce = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
        now = time.time()
        browser_hash = token_digest(browser_key)
        with self.database.connect() as connection:
            connection.execute(
                "DELETE FROM google_signin_requests WHERE expires_at<=? OR browser_hash=?",
                (now, browser_hash),
            )
            connection.execute(
                "INSERT INTO google_signin_requests VALUES(?,?,?,?,?,?)",
                (
                    token_digest(state),
                    browser_hash,
                    verifier,
                    nonce,
                    account_id,
                    now + STATE_SECONDS,
                ),
            )
        return self.provider.authorize(state, verifier, nonce=nonce)

    def is_linked(self, account_id):
        with self.database.connect() as connection:
            return bool(
                connection.execute(
                    "SELECT 1 FROM google_identities WHERE account_id=?", (account_id,)
                ).fetchone()
            )

    def complete(self, browser_key, account_id, state, code, *, session_token=None):
        self.require_enabled()
        with self.database.connect() as connection:
            request = connection.execute(
                "DELETE FROM google_signin_requests WHERE state_hash=? AND browser_hash=? "
                "AND expires_at>? AND account_id IS ? "
                "RETURNING verifier,nonce,account_id,expires_at",
                (token_digest(state), token_digest(browser_key), time.time(), account_id),
            ).fetchone()
        if request is None:
            raise DomainError(400, "This sign-in link expired or was replaced. Start again.")
        grant = self.provider.exchange(code, request["verifier"])
        subject, email, authoritative, name, photo = self.provider.verified_identity(
            grant, request["nonce"]
        )
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            # The provider exchange may outlive an account deletion, a password
            # rotation or a revoked browser. Recheck before linking a new identity.
            if (
                account_id
                and not connection.execute(
                    """SELECT 1 FROM credentials WHERE account_id=? AND kind='owner'
                   AND token_hash=? AND expires_at>?""",
                    (account_id, token_digest(session_token or ""), time.time()),
                ).fetchone()
            ):
                raise DomainError(403, "Sign in again before linking your account.")
            member, created = self.resolve_account(
                connection, account_id, subject, email, authoritative, name
            )
            self.fill_profile_defaults(connection, member, name, photo)
            if account_id:
                return None
            return Auth.issue(connection, member, "owner"), created

    @staticmethod
    def fill_profile_defaults(connection, account_id, name, photo):
        # Fill defaults once. An empty photo records an explicit removal.
        connection.execute(
            "INSERT INTO account_profiles(account_id,display_name) "
            "SELECT id,username FROM accounts WHERE id=? "
            "ON CONFLICT(account_id) DO NOTHING",
            (account_id,),
        )
        connection.execute(
            """UPDATE account_profiles SET display_name=CASE
                 WHEN display_name=(SELECT username FROM accounts WHERE id=?) AND ?!=''
                   AND member_profile_saved=0 THEN ? ELSE display_name END,
                 photo_url=COALESCE(photo_url,?)
               WHERE account_id=?""",
            (account_id, name, name, photo, account_id),
        )

    def resolve_account(self, connection, account_id, subject, email, authoritative, name):
        linked = connection.execute(
            "SELECT account_id FROM google_identities WHERE subject=?", (subject,)
        ).fetchone()
        existing = connection.execute(
            """SELECT p.account_id, a.username, a.must_change_password,
                      pref.legacy_google_login,
                      EXISTS(SELECT 1 FROM profile_imports i WHERE i.account_id=p.account_id
                             AND i.provider='google') AS imported_google,
                      EXISTS(SELECT 1 FROM google_identities g WHERE g.account_id=p.account_id)
                      AS linked_google
               FROM account_profiles p JOIN accounts a ON a.id=p.account_id
               LEFT JOIN account_preferences pref ON pref.account_id=p.account_id
               WHERE p.email=? OR p.google_discovery_email=?""",
            (email, email),
        ).fetchall()
        if account_id:
            if linked and linked["account_id"] == account_id:
                return account_id, False
            if (
                linked
                or connection.execute(
                    "SELECT 1 FROM google_identities WHERE account_id=?", (account_id,)
                ).fetchone()
            ):
                raise DomainError(409, "This Google account or Hivelane account is already linked.")
            if any(member["account_id"] != account_id for member in existing):
                raise DomainError(409, "This Google email is used by another Hivelane account.")
            self.link(connection, subject, account_id)
            return account_id, False
        if linked:
            return linked["account_id"], False
        if existing:
            member = existing[0]
            # Legacy imports recorded a verified Gmail address, but no Google subject.
            # Upgrade only a unique match to the same currently verified Gmail address.
            if (
                len(existing) != 1
                or not authoritative
                or not email.endswith("@gmail.com")
                or not member["imported_google"]
                or not member["legacy_google_login"]
                or member["linked_google"]
                or member["must_change_password"]
                or is_administrator(
                    connection, member["account_id"], self.provider.settings.admin_users
                )
            ):
                raise DomainError(
                    409, "Sign in to your existing Hivelane account to confirm and link Google."
                )
            self.link(connection, subject, member["account_id"])
            return member["account_id"], False
        base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:15] or "member"
        username = f"{base}_{secrets.token_hex(4)}"
        while (
            username in self.provider.settings.admin_users
            or connection.execute("SELECT 1 FROM accounts WHERE username=?", (username,)).fetchone()
        ):
            username = f"{base}_{secrets.token_hex(4)}"
        account_id = create_member(
            connection, username, name or username, email if authoritative else None
        )
        self.link(connection, subject, account_id)
        return account_id, True

    @staticmethod
    def link(connection, subject, account_id):
        connection.execute(
            "UPDATE account_preferences SET legacy_google_login=0 WHERE account_id=?", (account_id,)
        )
        connection.execute(
            "INSERT INTO google_identities(subject,account_id) VALUES(?,?)", (subject, account_id)
        )
