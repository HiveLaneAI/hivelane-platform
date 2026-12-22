"""A shareable invitation is a way to find an account, never a permission grant."""

import hmac
import secrets
import time
from contextlib import contextmanager
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.identity.community import Community
from hivelane.modules.identity.invite_handoff import ALPHABET, format_code, normalize_code
from hivelane.modules.identity.service import Auth
from hivelane.security import token_digest

LIFETIME = 7 * 24 * 3600


class Invites:
    def __init__(self, database, settings, principal, digest, peer):
        self.db = database
        self.origin = settings.site_origin or settings.mcp_public_url
        self.cipher = Fernet(settings.friend_invite_key) if settings.friend_invite_key else None
        self.owner = principal
        self.digest = digest
        self.peer = peer

    @contextmanager
    def transaction(self, action=None, limit=60):
        # Preview has the same limits for both transports, applied before parsing.
        if action:
            rate_limit(self.db, f"invite:{action}:account:{self.owner.account_id}", limit, 300)
            rate_limit(self.db, f"invite:{action}:ip:{self.peer}", limit * 5, 300)
        with self.db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            current = Auth.authenticate_digest(c, self.digest)
            if (
                current != self.owner
                or current.must_change_password
                or current.kind != "owner"
                or current.username.startswith("~")
            ):
                raise DomainError(401, "Please sign in again.")
            yield c, time.time()

    def card(self, row, code=None):
        if row is None:
            return {"invite": None}
        if not code and self.cipher and row["sealed"]:
            try:
                candidate = self.cipher.decrypt(row["sealed"]).decode("ascii")
                if token_digest(candidate) == row["code_hash"]:
                    code = candidate
            except InvalidToken:
                # Lost/rotated key. Do not mint a replacement without the owner's consent.
                pass
        return {
            "invite": dict(
                id=row["id"],
                code=code,
                expires_at=row["expires_at"],
                remaining=row["remaining"],
                redisplay=bool(row["sealed"] and code),
            )
        }

    def active(self, c, now):
        return c.execute(
            "SELECT * FROM friend_invites WHERE owner=? AND revoked_at IS NULL AND expires_at>?",
            (self.owner.account_id, now),
        ).fetchone()

    def current(self):
        with self.transaction() as (c, now):
            return self.card(self.active(c, now))

    def create(self, request_id, replace_id):
        account = self.owner.account_id
        with self.transaction("issue", 12) as (c, now):
            # Remove expired private material and keep one extra week for aggregated reporting.
            c.execute("DELETE FROM friend_invites WHERE expires_at<=?", (now - LIFETIME,))
            c.execute(
                """UPDATE friend_invites SET revoked_at=expires_at,sealed=NULL
                         WHERE revoked_at IS NULL AND expires_at<=?""",
                (now,),
            )
            active = self.active(c, now)
            existing = c.execute(
                "SELECT id,replaces FROM friend_invites WHERE owner=? AND request_id=?",
                (account, request_id),
            ).fetchone()
            if existing:
                if active and existing["id"] == active["id"] and existing["replaces"] == replace_id:
                    return self.card(active)
                raise DomainError(409, "This action is no longer current. Check your invite.")
            if (active["id"] if active else None) != replace_id:
                raise DomainError(409, "Your invitation changed. Check the current invite first.")
            if active:
                c.execute(
                    "UPDATE friend_invites SET revoked_at=?,sealed=NULL WHERE id=?",
                    (now, replace_id),
                )
            code = format_code("".join(secrets.choice(ALPHABET) for _ in range(12)))
            sealed = self.cipher.encrypt(code.encode()) if self.cipher else None
            c.execute(
                """INSERT INTO friend_invites
                  (id,owner,request_id,replaces,code_hash,sealed,created_at,expires_at)
                  VALUES (?,?,?,?,?,?,?,?)""",
                (
                    str(uuid4()),
                    account,
                    request_id,
                    replace_id,
                    token_digest(code),
                    sealed,
                    now,
                    now + LIFETIME,
                ),
            )
            return self.card(self.active(c, now), code)

    def revoke(self, identifier):
        with self.transaction("revoke") as (c, now):
            if not c.execute(
                """UPDATE friend_invites SET revoked_at=COALESCE(revoked_at,?),
                    sealed=NULL WHERE id=? AND owner=?""",
                (now, identifier, self.owner.account_id),
            ).rowcount:
                raise DomainError(404, "Invite unavailable.")

    def share(self, identifier, method):
        with self.transaction("share") as (c, now):
            active = self.active(c, now)
            if not active or active["id"] != identifier:
                raise DomainError(404, "Invite unavailable.")
            c.execute(
                """INSERT INTO friend_invite_shares VALUES (?,?,1)
                         ON CONFLICT(invite,method) DO UPDATE SET attempts=attempts+1""",
                (identifier, method),
            )

    def resolve(self, value, confirmation=None):
        """Never accept an account ID from the client. Repeat the lookup on confirmation."""
        viewer = self.owner.account_id
        with self.transaction("request" if confirmation is not None else None) as (c, now):
            code = normalize_code(value, self.origin)
            row = c.execute(
                """SELECT i.id,i.owner,i.remaining,a.username FROM friend_invites i
                        JOIN accounts a ON a.id=i.owner WHERE i.code_hash=? AND i.revoked_at IS NULL
                        AND i.expires_at>? AND a.username NOT LIKE '~%'
                        AND a.must_change_password=0""",
                (token_digest(code), now),
            ).fetchone()
            if not row:
                return {"status": "unavailable"}
            invite, issuer, remaining, name = row
            card = {"username": name, "viewer": self.owner.username}
            if issuer == viewer:
                return dict(card, status="self")
            previous = c.execute(
                "SELECT contact_id,closed_at FROM friend_invite_visits WHERE invite=? AND viewer=?",
                (invite, viewer),
            ).fetchone()
            # Even the last sender can recover a lost response, without consuming another slot.
            if not remaining and not (previous and previous["contact_id"]):
                return {"status": "unavailable"}
            pair = c.execute(
                """SELECT id,sender_id,accepted_at FROM contact_requests
                        WHERE (sender_id=? AND recipient_id=?)
                           OR (sender_id=? AND recipient_id=?)""",
                (issuer, viewer, viewer, issuer),
            ).fetchone()
            if pair:
                status = (
                    "friends"
                    if pair["accepted_at"] is not None
                    else ("sent" if pair["sender_id"] == viewer else "received")
                )
                return dict(card, status=status, contact_id=pair["id"])
            if previous and (previous["closed_at"] is not None or previous["contact_id"]):
                return {"status": "unavailable"}
            # A changed session, account, name or invitation requires a fresh confirmation.
            binding = f"invite-v1:{invite}:{issuer}:{name}:{viewer}:{self.owner.username}"
            expected = hmac.new(self.digest.encode(), binding.encode(), "sha256").hexdigest()
            if confirmation is None:
                c.execute(
                    """INSERT INTO friend_invite_visits(invite,viewer,previewed_at)
                         VALUES (?,?,?) ON CONFLICT(invite,viewer) DO NOTHING""",
                    (invite, viewer, now),
                )
                return dict(card, status="available", confirmation=expected)
            if not previous or not hmac.compare_digest(confirmation, expected):
                raise DomainError(409, "Preview this invitation again before sending.")
            contact = Community.request_in(c, viewer, name, issuer)
            c.execute("UPDATE friend_invites SET remaining=remaining-1 WHERE id=?", (invite,))
            c.execute(
                """UPDATE friend_invite_visits SET contact_id=?,requested_at=?
                         WHERE invite=? AND viewer=?""",
                (contact, now, invite, viewer),
            )
            return dict(card, status="sent", contact_id=contact)
