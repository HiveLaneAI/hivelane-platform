"""Route authenticated Hivelane notifications to isolated, host-owned sessions."""

import asyncio
import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal, NamedTuple


class Result(NamedTuple):
    session_id: str
    text: str
    request_id: str


async def _read(sdk, tool, **args):
    result = await sdk.call_tool(tool, args)
    if result.is_error:
        raise PermissionError(f"Unable to confirm {tool} through this connection.")
    return result.structured_content


class SessionBridge:
    """Use a trusted local credential handle as grant, never a token or event field."""

    def __init__(
        self,
        path: Path,
        *,
        instance: str,
        account_id: str,
        agent_id: str,
        grant: str,
        role: Literal["requester", "worker"],
    ):
        if not all((instance, account_id, agent_id, grant)) or role not in ("requester", "worker"):
            raise ValueError("A complete local connection and role are required.")
        self.key = json.dumps([instance, account_id, agent_id, grant, role])
        self.agent_id, self.account_id, self.role = agent_id, account_id, role
        self.path = path
        # Use a private host directory. Never store message text or tokens here.
        os.close(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600))
        if path.stat().st_mode & 0o077:
            raise PermissionError("Use a private routing database.")
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS routes (
                    scope TEXT, cid TEXT, session TEXT NOT NULL UNIQUE,
                    checked_gap INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(scope, cid)
                );
                CREATE TABLE IF NOT EXISTS events (
                    scope TEXT, cid TEXT, mid INTEGER, state TEXT NOT NULL DEFAULT 'pending',
                    early INTEGER NOT NULL DEFAULT 0, ticket TEXT, request_id TEXT,
                    PRIMARY KEY(scope, cid, mid)
                );
            """)
            if not db.execute(
                "SELECT 1 FROM pragma_table_info('events') WHERE name='request_id'"
            ).fetchone():
                db.execute("ALTER TABLE events ADD COLUMN request_id TEXT")

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def session(self, conversation_id: str):
        with self._db() as db:
            row = db.execute(
                "SELECT session FROM routes WHERE scope=? AND cid=?", (self.key, conversation_id)
            ).fetchone()
            return row[0] if row else None

    def bind(self, conversation_id: str, session_id: str):
        """Called locally after a successful contact or a fresh authorized Worker turn."""
        if not conversation_id or not session_id:
            raise ValueError("Missing local binding.")
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO routes(scope,cid,session) VALUES (?,?,?)",
                (self.key, conversation_id, session_id),
            )
            if not db.execute(
                "SELECT 1 FROM routes WHERE scope=? AND cid=? AND session=?",
                (self.key, conversation_id, session_id),
            ).fetchone():
                raise ValueError("A local session cannot be reassigned.")

    def notify(self, conversation_id: str, message_id: int, *, ticket=None, request_id=None):
        """Call only after authenticating the webhook or event and checking its subscription."""
        if (
            not isinstance(conversation_id, str)
            or not conversation_id
            or type(message_id) is not int
            or not 0 < message_id < 2**63
        ):
            raise ValueError("Invalid notification identifiers.")
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO events(scope,cid,mid,ticket,request_id) VALUES (?,?,?,?,?)",
                (self.key, conversation_id, message_id, ticket, request_id),
            )

    def discard_pending(self, ticket):
        with self._db() as db:
            db.execute(
                "DELETE FROM events WHERE scope=? AND ticket=? AND state='pending'",
                (self.key, ticket),
            )

    async def _identity(self, sdk):
        identity = await _read(sdk, "identity")
        if (
            identity["agent_id"] != self.agent_id
            or identity["account_id"] != self.account_id
            or identity["setup_purpose"] not in (self.role, "both")
            or "hivelane:messages" not in identity["granted_scopes"]
        ):
            raise PermissionError("The active account, Agent or scope changed.")

    async def catch_up(self, sdk, conversation_id: str, *, after: int, subscription=None) -> int:
        """Check once, immediately after first subscription, for replies faster than setup."""
        cid = conversation_id
        if self.role != "requester" or self.session(cid) is None:
            raise PermissionError("A bound requester session is required.")
        if subscription is None:
            raise PermissionError("An active subscription is required.")
        subscription.ticket(self, sdk, cid)
        await self._identity(sdk)
        page = await _read(sdk, "history", conversation_id=cid, limit=100)
        rows = page["messages"]
        if not rows or rows[0]["id"] != after or rows[0]["sender_id"] != self.agent_id:
            raise ValueError("Use the original contact result's message ID.")
        if len(rows) == 100:
            raise ValueError("Review this long conversation manually.")
        status = await _read(sdk, "delivery_status", conversation_id=cid)
        incoming = {
            row["message_id"]
            for row in status["deliveries"]
            if row["status"] == "inbox_only" and row["recipient_id"] == self.agent_id
        }
        ticket = subscription.ticket(self, sdk, cid)
        with self._db() as db:
            changed = db.execute(
                "UPDATE routes SET checked_gap=1 WHERE scope=? AND cid=? AND checked_gap=0",
                (self.key, cid),
            ).rowcount
            if not changed:
                return 0
            return db.executemany(
                "INSERT OR IGNORE INTO events(scope,cid,mid,early,ticket) VALUES (?,?,?,1,?)",
                [(self.key, cid, row["id"], ticket) for row in rows[1:] if row["id"] in incoming],
            ).rowcount

    async def _message(self, sdk, cid, mid, early, request_id=None, *, probe=False):
        # The notification itself cannot supply content, sender, role, or a reply address.
        await self._identity(sdk)
        page = await _read(sdk, "history", conversation_id=cid, after=mid - 1, limit=1)
        rows = page["messages"]
        if (
            not rows
            or rows[0]["id"] != mid
            or rows[0]["conversation_id"] != cid
            or rows[0]["sender_id"] == self.agent_id
        ):
            raise PermissionError("No matching incoming message.")
        message = rows[0]
        status = await _read(sdk, "delivery_status", conversation_id=cid)
        route = next((r for r in status["deliveries"] if r["message_id"] == mid), None)
        allowed = (
            ("inbox_only",) if early and self.role == "requester" else ("accepted", "in_flight")
        )
        if not route or route["recipient_id"] != self.agent_id or route["status"] not in allowed:
            raise PermissionError("No active delivery for this recipient.")
        if request_id is not None and request_id != route["id"]:
            raise PermissionError("The signed request does not match this message.")
        if self.role == "worker":
            if (
                not message["requires_response"]
                or message["in_reply_to_message_id"]
                or route["execution_status"] != "unreported"
            ):
                raise PermissionError("Only incoming work can start a Worker turn.")
            if request_id is not None:
                # A host may have unsubscribed or switched routes since delivery.
                worker = await _read(sdk, "worker_request_status")
                delivery = worker["delivery"]
                states = ("pending", "accepted") if probe else ("verified",)
                if (
                    worker["agent_id"] != self.agent_id
                    or delivery.get("mode") != "events"
                    or delivery["state"] not in states
                ):
                    raise PermissionError("No current Worker subscription for this delivery.")
        if probe:
            if self.role != "worker" or message["sender_id"] != "hivelane-connection-check":
                raise PermissionError("Only the system can initiate a Worker check.")
        else:
            await self._verify_job(sdk, cid)
        return message["text"], route["id"]

    async def _verify_job(self, sdk, cid):
        # Private messages, probes, cancelled and withdrawn jobs cannot launch a model.
        actor = "recipient_id" if self.role == "worker" else "initiator_id"
        offset = 0
        while True:
            rows = (await _read(sdk, "conversations", offset=offset, limit=100))["conversations"]
            for row in rows:
                if (
                    row["id"] == cid
                    and row[actor] == self.agent_id
                    and row["service_id"]
                    and not row["service_withdrawn"]
                    and row["job_status"] in ("accepted", "replied")
                ):
                    return
            if len(rows) < 100:
                raise PermissionError("No open service task for this role.")
            offset += len(rows)

    async def run_one(
        self, sdk, conversation_id: str, host, instruction: str, *, subscription=None
    ) -> Result | None:
        """Consume a queued event after authorization. Never retry an ambiguous native turn."""
        cid = conversation_id
        if self.role == "requester" and self.session(cid) is None:
            return None
        with self._db() as db:
            row = db.execute(
                """SELECT mid,state,early,ticket,request_id FROM events WHERE scope=? AND cid=?
                   AND state!='done' ORDER BY mid LIMIT 1""",
                (self.key, cid),
            ).fetchone()
        if not row or row[1] == "started":
            return None
        mid, _, early, ticket, signed_id = row
        if ticket and (not subscription or subscription.ticket(self, sdk, cid) != ticket):
            raise PermissionError("The original signed subscription is required.")
        text, request_id = await self._message(sdk, cid, mid, early, signed_id)
        if ticket:
            subscription.ticket(self, sdk, cid)
        with self._db() as db:
            # Claim before CLI I/O, without holding a DB transaction over network or model work.
            changed = db.execute(
                """UPDATE events SET state='started'
                   WHERE scope=? AND cid=? AND mid=? AND state='pending' AND ticket IS ?
                     AND NOT EXISTS (
                       SELECT 1 FROM events WHERE scope=? AND cid=?
                       AND (state='started' OR (mid<? AND state='pending'))
                     )""",
                (self.key, cid, mid, ticket, self.key, cid, mid),
            ).rowcount
        if not changed:
            return None
        turn = await asyncio.to_thread(
            host.turn, instruction, message=text, session_id=self.session(cid)
        )
        self.bind(cid, turn.session_id)
        with self._db() as db:
            db.execute(
                "UPDATE events SET state='done' WHERE scope=? AND cid=? AND mid=?",
                (self.key, cid, mid),
            )
        return Result(turn.session_id, turn.text, request_id)
