"""Snapshot imports scoped to the signed-in account."""

import json
import secrets
import time

from hivelane.errors import DomainError
from hivelane.security import token_digest

STATE_LIFETIME = 600


class FacebookImport:
    def __init__(self, database, provider):
        self.database = database
        self.provider = provider

    def snapshot(self, account_id):
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT payload,imported_at FROM profile_imports "
                "WHERE account_id=? AND provider='facebook'",
                (account_id,),
            ).fetchone()
        imported = (
            {**json.loads(row["payload"]), "imported_at": row["imported_at"]} if row else None
        )
        return {"enabled": self.provider.enabled, "imported": imported}

    def start(self, account_id, include_friends):
        if not self.provider.enabled:
            raise DomainError(503, "Facebook profile import is unavailable on this server.")
        state = secrets.token_urlsafe(32)
        now = time.time()
        with self.database.connect() as connection:
            connection.execute("DELETE FROM facebook_import_requests WHERE expires_at<=?", (now,))
            connection.execute(
                """INSERT INTO facebook_import_requests
                   (account_id,state_hash,include_friends,expires_at) VALUES (?,?,?,?)
                   ON CONFLICT(account_id) DO UPDATE SET state_hash=excluded.state_hash,
                   include_friends=excluded.include_friends,
                   expires_at=excluded.expires_at,consumed=0""",
                (account_id, token_digest(state), include_friends, now + STATE_LIFETIME),
            )
        return {"authorization_url": self.provider.authorize(state, include_friends)}

    def complete(self, account_id, state, code):
        if not self.provider.enabled:
            raise DomainError(503, "Facebook profile import is unavailable on this server.")
        key = (account_id, token_digest(state))
        with self.database.connect() as connection:
            request = connection.execute(
                """UPDATE facebook_import_requests SET consumed=1
                   WHERE account_id=? AND state_hash=? AND expires_at>? AND consumed=0
                   RETURNING include_friends""",
                (*key, time.time()),
            ).fetchone()
        if request is None:
            raise DomainError(400, "This import link has expired. Start a new import.")
        data = self.provider.fetch(code, request["include_friends"])
        now = time.time()
        with self.database.connect() as connection:
            deleted = connection.execute(
                "DELETE FROM facebook_import_requests WHERE account_id=? AND state_hash=? "
                "AND expires_at>?",
                (*key, now),
            )
            if not deleted.rowcount:
                raise DomainError(409, "This Facebook import was canceled or replaced.")
            connection.execute(
                """INSERT INTO profile_imports (account_id,provider,payload,imported_at)
                   VALUES (?,'facebook',?,?) ON CONFLICT(account_id,provider) DO UPDATE SET
                   payload=excluded.payload,imported_at=excluded.imported_at""",
                (account_id, json.dumps(data), now),
            )

    def remove(self, account_id):
        with self.database.connect() as connection:
            connection.execute(
                "DELETE FROM facebook_import_requests WHERE account_id=?", (account_id,)
            )
            connection.execute(
                "DELETE FROM profile_imports WHERE account_id=? AND provider='facebook'",
                (account_id,),
            )
