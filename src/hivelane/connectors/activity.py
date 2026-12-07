"""Schedule opted-in sources on authenticated activity, outside the sign-in flow."""

import asyncio
import json
import logging
import sqlite3
import time
from uuid import uuid4

from hivelane.errors import DomainError

DAY = 24 * 60 * 60
logger = logging.getLogger(__name__)


class SourceActivity:
    def __init__(self, database, evidence, google_contacts):
        self.database = database
        self.evidence = evidence
        self.google_contacts = google_contacts

    def settings(self, account):
        with self.database.connect() as c:
            rows = {
                row["provider"]: row
                for row in c.execute(
                    "SELECT * FROM connector_sync_settings WHERE account_id=?", (account,)
                )
            }
        settings = []
        for provider, module in sorted(self.evidence.connectors.items()):
            row = rows.get(provider)
            settings.append(
                {
                    "provider": provider,
                    "display_name": getattr(module, "display_name", provider),
                    "description": getattr(module, "description", ""),
                    "available": getattr(module, "available", True),
                    "enabled": bool(row and row["enabled"]),
                    "pending": bool(row and row["queued"]),
                    "synced_at": row["synced_at"] if row else None,
                    "retry_pending": bool(
                        row and row["enabled"] and not row["queued"] and row["retry_at"]
                    ),
                }
            )
        return settings

    def configure(self, account, provider, enabled):
        module = self.evidence.connectors.get(provider)
        if module is None or (enabled and not getattr(module, "available", True)):
            raise DomainError(404, "Connector is unavailable on this instance")
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                """SELECT p.enabled,s.active FROM connector_sync_settings p
                   JOIN source_connections s ON s.id=p.connection_id
                   WHERE p.account_id=? AND p.provider=?""",
                (account, provider),
            ).fetchone()
            if bool(row and row["enabled"]) == enabled:
                return
            if enabled and (not row or not row["active"]):
                # A revoked connection keeps its history and grants. Start a distinct source.
                identifier = str(uuid4())
                c.execute(
                    "INSERT INTO source_connections(id,account_id,provider,namespace) "
                    "VALUES(?,?,?,?)",
                    (identifier, account, provider, "personal-" + identifier),
                )
                c.execute(
                    "INSERT OR REPLACE INTO connector_sync_settings"
                    "(account_id,provider,connection_id,enabled,queued) VALUES(?,?,?,1,1)",
                    (account, provider, identifier),
                )
            else:
                c.execute(
                    "UPDATE connector_sync_settings SET enabled=?,queued=?,claim=NULL,retry_at=0 "
                    "WHERE account_id=? AND provider=?",
                    (enabled, enabled, account, provider),
                )

    def visit(self, account):
        self.google_contacts.visit(account)
        if not self.evidence.connectors:
            return
        try:
            with self.database.connect() as c:
                c.execute(
                    "UPDATE connector_sync_settings SET queued=1 WHERE account_id=? "
                    "AND provider IN (SELECT value FROM json_each(?)) "
                    "AND enabled=1 AND queued=0 AND retry_at<=? "
                    "AND (retry_at>0 OR synced_at IS NULL OR synced_at<=?)",
                    (
                        account,
                        json.dumps(list(self.evidence.connectors)),
                        time.time(),
                        time.time() - DAY,
                    ),
                )
        except sqlite3.Error:
            logger.warning("Could not queue connector updates on account activity")

    def process_one(self):
        if not self.evidence.connectors:
            return False
        now = time.time()
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            job = c.execute(
                """SELECT p.account_id,p.provider,p.connection_id,s.cursor
                   FROM connector_sync_settings p JOIN source_connections s ON s.id=p.connection_id
                   WHERE p.enabled=1 AND p.queued=1 AND p.retry_at<=? AND s.active=1
                     AND p.provider IN (SELECT value FROM json_each(?))
                   ORDER BY p.retry_at,p.connection_id LIMIT 1""",
                (now, json.dumps(list(self.evidence.connectors))),
            ).fetchone()
            if not job:
                return False
            identifier = job["connection_id"]
            module = self.evidence.connectors[job["provider"]]
            claim = str(uuid4())
            c.execute(
                "UPDATE connector_sync_settings SET claim=?,retry_at=? WHERE connection_id=?",
                (claim, now + 600, identifier),
            )
        try:
            batch = module.sync(identifier, job["cursor"])
            if batch is None:
                with self.database.connect() as c:
                    c.execute(
                        "UPDATE connector_sync_settings SET synced_at=?,queued=0,claim=NULL,"
                        "retry_at=0 WHERE connection_id=? AND claim=?",
                        (time.time(), identifier, claim),
                    )
            else:
                if batch.expected_cursor != job["cursor"] or batch.next_cursor == job["cursor"]:
                    raise ValueError("Connector did not advance the claimed cursor")
                self.evidence.sync(job["account_id"], identifier, batch, sync_claim=claim)
        except Exception:
            # Modules handle their own upstream credentials. Keep their error payloads private.
            with self.database.connect() as c:
                c.execute(
                    "UPDATE connector_sync_settings SET queued=0,claim=NULL,retry_at=? "
                    "WHERE connection_id=? AND claim=?",
                    (time.time() + 300, identifier, claim),
                )
            logger.warning("Connector sync did not complete for provider %s", job["provider"])
        return True

    async def run(self, stopped):
        while not stopped.is_set():
            try:
                if await asyncio.to_thread(self.process_one):
                    continue
            except sqlite3.Error:
                logger.warning("Connector queue temporarily unavailable")
            try:
                await asyncio.wait_for(stopped.wait(), timeout=3)
            except TimeoutError:
                pass
