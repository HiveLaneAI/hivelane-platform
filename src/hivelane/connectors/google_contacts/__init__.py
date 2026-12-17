"""Owner-bound, replaceable Contacts cache. The recovery backup contains only the primary DB."""

import asyncio
import base64
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time

from cryptography.fernet import Fernet, InvalidToken

from hivelane.errors import DomainError

DAY = 86400
INACTIVITY = 90 * DAY
logger = logging.getLogger(__name__)


class GoogleContactSync:
    def __init__(self, database, provider):
        self.database = database
        self.provider = provider
        self.path = database.path.with_name("google-contacts.sqlite3")

    def attach(self, connection):
        connection.execute("ATTACH DATABASE ? AS contacts_cache", (str(self.path),))
        connection.execute("PRAGMA contacts_cache.secure_delete=ON")

    def initialize(self, *, adopt_legacy=False):
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        with self.database.connect() as c:
            self.attach(c)
            c.execute("BEGIN IMMEDIATE")
            c.execute("""CREATE TABLE IF NOT EXISTS contacts_cache.imports(
                account_id TEXT PRIMARY KEY, fingerprints TEXT NOT NULL,
                credential BLOB, synced_at REAL NOT NULL, last_visit REAL NOT NULL,
                queued INTEGER NOT NULL DEFAULT 0, claim TEXT, retry_at REAL NOT NULL DEFAULT 0)""")
            columns = {row[1] for row in c.execute("PRAGMA contacts_cache.table_info(imports)")}
            if "paused" not in columns:
                c.execute(
                    "ALTER TABLE contacts_cache.imports ADD COLUMN paused "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            c.execute("""CREATE TABLE IF NOT EXISTS contacts_cache.stops(
                account_id TEXT PRIMARY KEY, stopped_at REAL NOT NULL)""")
            c.execute(
                "CREATE INDEX IF NOT EXISTS contacts_cache.sync_queue ON imports(retry_at) "
                "WHERE queued=1"
            )
            c.execute("CREATE INDEX IF NOT EXISTS contacts_cache.inactive ON imports(last_visit)")
            c.execute("PRAGMA main.secure_delete=ON")
            # One-time imports have no offline grant. Preserve them without enabling sync.
            rows = c.execute("""SELECT account_id,payload,imported_at FROM profile_imports
                WHERE provider='google' AND (json_type(payload,'$.contact_fingerprints') IS NOT NULL
                OR json_type(payload,'$.contacts') IS NOT NULL)""").fetchall()
            for row in rows:
                data = json.loads(row["payload"])
                hashes = data.pop("contact_fingerprints", [])
                data.pop("contacts", None)
                if data["contacts_included"] and not adopt_legacy:
                    # Restoring a historical primary DB must never recreate contact matches.
                    self.clear(c, row["account_id"], remove_preview=True)
                    continue
                if data["contacts_included"]:
                    c.execute(
                        """INSERT OR IGNORE INTO contacts_cache.imports
                        (account_id,fingerprints,synced_at,last_visit) VALUES(?,?,?,?)""",
                        (row["account_id"], json.dumps(hashes), row["imported_at"], time.time()),
                    )
                c.execute(
                    "UPDATE profile_imports SET payload=? WHERE provider='google' AND account_id=?",
                    (json.dumps(data), row["account_id"]),
                )
        if rows or adopt_legacy:
            # Recovery snapshots copy SQLite pages, including previously freed space.
            with self.database.connect() as c:
                c.execute("VACUUM")
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def fingerprint(self, account_id, email):
        message = f"google-contacts:{account_id}:{email}"
        return hmac.digest(
            self.provider.settings.google_profile_client_secret.encode(), message.encode(), "sha256"
        ).hex()

    def cipher(self, account_id):
        key = hmac.digest(
            self.provider.settings.google_profile_client_secret.encode(),
            f"google-refresh-v1:{account_id}".encode(),
            "sha256",
        )
        return Fernet(base64.urlsafe_b64encode(key))

    def save(self, c, account, emails, token, now):
        hashes = sorted(self.fingerprint(account, email) for email in emails)
        credential = self.cipher(account).encrypt(token.encode()) if token else None
        c.execute(
            """INSERT OR REPLACE INTO contacts_cache.imports
            (account_id,fingerprints,credential,synced_at,last_visit) VALUES(?,?,?,?,?)""",
            (account, json.dumps(hashes), credential, now, now),
        )

    def configure(self, account, action):
        """An explicit owner action. Pause invalidates pending work, including in-flight writes."""
        with self.database.connect() as c:
            self.attach(c)
            c.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = c.execute(
                """SELECT paused,queued,retry_at FROM contacts_cache.imports
                WHERE account_id=? AND credential IS NOT NULL AND last_visit>?""",
                (account, now - INACTIVITY),
            ).fetchone()
            if not row:
                raise DomainError(409, "Connect Google Contacts again to enable sync.")
            if action == "pause":
                c.execute(
                    """UPDATE contacts_cache.imports SET paused=1, queued=0, claim=NULL,
                    retry_at=0 WHERE account_id=?""",
                    (account,),
                )
                c.execute("DELETE FROM google_import_requests WHERE account_id=?", (account,))
                return
            if not self.provider.enabled:
                raise DomainError(503, "Google Contacts is unavailable.")
            if row["paused"] and action != "resume":
                raise DomainError(409, "Resume sync before refreshing.")
            if not row["queued"] and row["retry_at"] > now:
                raise DomainError(429, "Wait a few minutes before retrying.")
            c.execute(
                "UPDATE contacts_cache.imports SET paused=0,queued=1,last_visit=? "
                "WHERE account_id=?",
                (now, account),
            )

    def visit(self, account):
        try:
            self._record_visit(account)
        except sqlite3.Error:
            logger.warning("Google Contacts revisit could not be recorded")

    def _record_visit(self, account):
        now = time.time()
        with self.database.connect() as c:
            self.attach(c)
            row = c.execute(
                "SELECT last_visit,synced_at,credential IS NOT NULL AND paused=0 AS active,queued,"
                "retry_at FROM contacts_cache.imports WHERE account_id=?",
                (account,),
            ).fetchone()
            if not row or (
                row["last_visit"] >= now - 60
                and (
                    not row["active"]
                    or row["queued"]
                    or row["synced_at"] > now - DAY
                    or row["retry_at"] > now
                )
            ):
                return
            # Only a verified web session or an authenticated agent operation calls visit.
            # An expired import cannot be revived by a visit before the sweeper runs.
            c.execute(
                """UPDATE contacts_cache.imports SET last_visit=?,
                queued=CASE WHEN credential IS NOT NULL AND paused=0
                AND synced_at<=? AND retry_at<=?
                THEN 1 ELSE queued END WHERE account_id=? AND last_visit>?
                AND (last_visit<? OR (queued=0 AND credential IS NOT NULL
                AND synced_at<=? AND retry_at<=?))""",
                (now, now - DAY, now, account, now - INACTIVITY, now - 60, now - DAY, now),
            )

    def revoke_removed(self, account, credential):
        if not credential or not self.provider.enabled:
            return
        try:
            token = self.cipher(account).decrypt(credential).decode()
            if self.provider.revoke(token):
                return
        except InvalidToken:
            pass
        logger.warning("Google revocation could not be confirmed after local deletion")

    @staticmethod
    def clear(c, account, *, remove_preview=False):
        row = c.execute(
            "DELETE FROM contacts_cache.imports WHERE account_id=? RETURNING credential", (account,)
        ).fetchone()
        c.execute("INSERT OR REPLACE INTO contacts_cache.stops VALUES(?,?)", (account, time.time()))
        c.execute("DELETE FROM google_import_requests WHERE account_id=?", (account,))
        c.execute(
            "UPDATE account_profiles SET google_discovery_email=NULL,contact_discoverable=0 "
            "WHERE account_id=? AND google_discovery_email IS NOT NULL",
            (account,),
        )
        if remove_preview:
            c.execute(
                "DELETE FROM profile_imports WHERE account_id=? AND provider='google'", (account,)
            )
        else:
            c.execute(
                """UPDATE profile_imports SET payload=json_set(payload,
                '$.contacts_included',json('false'),'$.has_more_contacts',json('false'))
                WHERE account_id=? AND provider='google'""",
                (account,),
            )

        return row["credential"] if row else None

    def sweep(self):
        removed = []
        now = time.time()
        with self.database.connect() as c:
            self.attach(c)
            c.execute("BEGIN IMMEDIATE")
            for row in c.execute(
                "SELECT account_id FROM contacts_cache.imports WHERE last_visit<=?",
                (now - INACTIVITY,),
            ).fetchall():
                removed.append((row[0], self.clear(c, row[0], remove_preview=True)))
            # Consent attempts are valid for ten minutes at most.
            c.execute("DELETE FROM contacts_cache.stops WHERE stopped_at<?", (now - DAY,))

        for account, credential in removed:
            self.revoke_removed(account, credential)

    def process_one(self):
        now = time.time()
        claim = secrets.token_hex(16)
        with self.database.connect() as c:
            self.attach(c)
            if not c.execute(
                "SELECT 1 FROM contacts_cache.imports WHERE queued=1 AND retry_at<=? LIMIT 1",
                (now,),
            ).fetchone():
                return False
            row = c.execute(
                """UPDATE contacts_cache.imports SET claim=?,retry_at=?
                WHERE account_id=(SELECT account_id FROM contacts_cache.imports
                WHERE queued=1 AND credential IS NOT NULL AND paused=0
                AND retry_at<=? AND last_visit>?
                ORDER BY synced_at LIMIT 1) RETURNING account_id,credential""",
                (claim, now + 600, now, now - INACTIVITY),
            ).fetchone()
        if not row:
            return False
        account = row["account_id"]
        try:
            cipher = self.cipher(account)
            refresh = cipher.decrypt(row["credential"]).decode()
            grant = self.provider.refresh(refresh)
            rotated = grant.get("refresh_token")
            if rotated:
                # The old token can expire as soon as Google issues a replacement.
                with self.database.connect() as c:
                    self.attach(c)
                    updated = c.execute(
                        "UPDATE contacts_cache.imports SET credential=? "
                        "WHERE account_id=? AND claim=?",
                        (cipher.encrypt(rotated.encode()), account, claim),
                    )
                    if not updated.rowcount:
                        return True
            emails, _ = self.provider.contacts(grant["access_token"])
            hashes = json.dumps(sorted(self.fingerprint(account, email) for email in emails))
        except (DomainError, InvalidToken) as error:
            with self.database.connect() as c:
                self.attach(c)
                c.execute("BEGIN IMMEDIATE")
                if not c.execute(
                    "SELECT 1 FROM contacts_cache.imports WHERE account_id=? AND claim=?",
                    (account, claim),
                ).fetchone():
                    return True
                if isinstance(error, InvalidToken) or error.status_code in (401, 403):
                    self.clear(c, account)
                else:
                    c.execute(
                        "UPDATE contacts_cache.imports SET queued=0,claim=NULL,retry_at=? "
                        "WHERE account_id=?",
                        (time.time() + 300, account),
                    )
            return True
        with self.database.connect() as c:
            self.attach(c)
            c.execute(
                """UPDATE contacts_cache.imports SET fingerprints=?,synced_at=?,
                queued=0,claim=NULL,retry_at=0 WHERE account_id=? AND claim=?""",
                (hashes, time.time(), account, claim),
            )
        return True

    async def run(self, stopped):
        next_sweep = 0
        while not stopped.is_set():
            try:
                if time.monotonic() >= next_sweep:
                    await asyncio.to_thread(self.sweep)
                    next_sweep = time.monotonic() + 300
                if self.provider.enabled and await asyncio.to_thread(self.process_one):
                    continue
            except (OSError, sqlite3.Error):
                logger.error("Google Contacts maintenance temporarily unavailable")
            try:
                await asyncio.wait_for(stopped.wait(), timeout=3)
            except TimeoutError:
                pass
