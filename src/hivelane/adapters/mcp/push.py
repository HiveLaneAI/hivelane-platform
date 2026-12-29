"""Single-process MCP push streams. A stream is a route, never an Agent-wide broadcast."""

import asyncio
import secrets
import time
from concurrent.futures import Future
from threading import Lock

import anyio
from mcp import MCPError
from starlette.concurrency import run_in_threadpool

from hivelane.modules.hosted.events import permitted as hosted_permitted
from hivelane.modules.messaging.event_routes import (
    StreamResult,
    job_check_key,
    live_worker,
    permitted,
    worker_route,
)
from hivelane.security import token_digest

from . import hosted_events
from .stream_transport import EventStream


class PushStreams:
    def __init__(self, events):
        self.events = events
        self.active = {}
        self.lock = Lock()

    async def listen(self, ctx, params):
        stream = EventStream(ctx, params.heartbeat_ms, params.cursor)
        row = await run_in_threadpool(self.events.subscription_grant, params)
        lease = StreamLease(self.events, row, params, stream)
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue(maxsize=1)
        with self.lock:
            self.active[lease.key] = (loop, queue)
        try:
            # The probe can be enqueued during acquisition. Do not emit it before active.
            await run_in_threadpool(lease.open)
            await stream.active(truncated=params.cursor is not None)
            while True:
                try:
                    occurrence, ack = await asyncio.wait_for(
                        queue.get(), stream.heartbeat_ms / 1000
                    )
                except TimeoutError:
                    if not await run_in_threadpool(lease.renew):
                        break
                    await stream.heartbeat()
                else:
                    if not ack.set_running_or_notify_cancel():
                        continue
                    try:
                        if not await run_in_threadpool(lease.renew):
                            break
                        await stream.event(occurrence)
                        if not ack.done():
                            ack.set_result(StreamResult.WRITTEN)
                    finally:
                        if not ack.done():
                            ack.set_result(StreamResult.CLOSED)
            if time.time() >= lease.until:
                await stream.terminated(
                    message="Access expired. Refresh OAuth and reopen this stream."
                )
            else:
                await stream.terminated(message="Subscription closed or access withdrawn.")
            return stream.result()
        except OSError:
            # A broken response stream must never become an accepted delivery.
            return stream.result()
        finally:
            with self.lock:
                self.active.pop(lease.key, None)
            if not queue.empty():
                _, ack = queue.get_nowait()
                if not ack.done():
                    ack.set_result(StreamResult.CLOSED)
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(lease.close)

    def send(self, key, occurrence):
        """Called on the outbox thread. No successful HTTP status is synthesized."""
        with self.lock:
            target = self.active.get(key)
        if not target:
            return StreamResult.CLOSED
        loop, queue = target
        ack = Future()

        def offer():
            if not ack.done():
                if key not in self.active or queue.full():
                    ack.set_result(StreamResult.CLOSED)
                else:
                    queue.put_nowait((occurrence, ack))

        try:
            loop.call_soon_threadsafe(offer)
            return ack.result(timeout=10)
        except (RuntimeError, TimeoutError):
            ack.cancel()
            raise OSError("Stream unavailable") from None


class StreamLease:
    """Claim exactly one destination while this OAuth request remains open."""

    def __init__(self, events, row, params, stream):
        self.events = events
        self.grant = row["grant_id"]
        self.agent = row["agent_id"]
        self.thread = getattr(params.arguments, "conversation_id", None)
        self.hosted = params.arguments.model_dump() if params.name == hosted_events.NAME else None
        self.order = None
        self.token = row["token_hash"]
        self.until = row["expires_at"]
        self.duration = max(30, 4 * stream.heartbeat_ms / 1000)
        # Fresh key per POST, including when two clients race with the same cursor.
        # Store only a fingerprint of the Worker session for owner-approved recovery.
        self.key = "push_" + secrets.token_hex(24)
        if not self.hosted and not self.thread:
            self.key += "." + token_digest(stream.channel)
        self.revision = secrets.token_hex(16)

    def expires(self):
        return min(self.until, time.time() + self.duration)

    def open(self):
        with self.events.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if not self.access(c):
                raise MCPError(-32024, "Subscription authorization expired")
            if self.hosted:
                order = hosted_permitted(c, self.grant, self.agent, **self.hosted)
                if not order:
                    raise MCPError(-32024, "Reply notification access required for this task")
                self.order = order["request_id"]
                _, _, generation, current = hosted_events.target(
                    c, order, self.key, self.grant, self.events.maximum
                )
                # Hosted routes require a non-null blob. A stream has no callback secret.
                hosted_events.bind(
                    c,
                    order,
                    self.key,
                    self.revision,
                    generation,
                    current,
                    expires=self.expires(),
                    verified_at=time.time(),
                    sealed=b"",
                )
                return
            if self.thread:
                self.events._current(c, self.thread, self.grant, self.agent, self.key)
                c.execute(
                    """UPDATE mcp_reply_routes SET subscription_id=?,revision=?,expires_at=?,
                    generation=generation+1,sealed_target=NULL,previous_key=NULL,rotate_until=NULL,
                    verified_at=NULL,target_hash=NULL,beta=1
                    WHERE conversation_id=? AND grant_id=?""",
                    (self.key, self.revision, self.expires(), self.thread, self.grant),
                )
                return
            self.events._job_target(c, self.grant, self.agent, self.key)
            now = time.time()
            c.execute("DELETE FROM mcp_worker_routes WHERE agent_id=?", (self.agent,))
            c.execute(
                """INSERT INTO mcp_worker_routes
                  (agent_id,grant_id,subscription_id,revision,verified_at,expires_at,beta,generation)
                   VALUES (?,?,?,?,?,?,1,?)""",
                (
                    self.agent,
                    self.grant,
                    self.key,
                    self.revision,
                    now,
                    self.expires(),
                    self.revision,
                ),
            )
            self.events.client.app.state.worker_check.enqueue(
                c, self.agent, job_check_key(worker_route(c, self.agent)), now, now
            )

    def access(self, c):
        now = time.time()
        scope = "hivelane:discover" if self.thread or self.hosted else "hivelane:worker-setup"
        return (
            now < self.until
            and c.execute(
                """SELECT 1 FROM oauth_tokens WHERE token_hash=? AND grant_id=?
               AND kind='access' AND expires_at>? AND consumed_at IS NULL
               AND EXISTS (SELECT 1 FROM json_each(scopes) WHERE value='hivelane:messages')
               AND EXISTS (SELECT 1 FROM json_each(scopes) WHERE value=?)""",
                (self.token, self.grant, now, scope),
            ).fetchone()
            is not None
        )

    def renew(self):
        with self.events.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            now = time.time()
            if not self.access(c):
                return False
            if self.hosted:
                if not hosted_permitted(
                    c, self.grant, self.agent, request_id=self.order, final=True
                ):
                    return False
                return (
                    c.execute(
                        """UPDATE mcp_hosted_routes SET expires_at=? WHERE request_id=?
                       AND subscription_id=? AND revision=? AND expires_at>?""",
                        (self.expires(), self.order, self.key, self.revision, now),
                    ).rowcount
                    == 1
                )
            if self.thread:
                if not permitted(c, self.thread, self.grant, self.agent):
                    return False
                return (
                    c.execute(
                        """UPDATE mcp_reply_routes SET expires_at=? WHERE conversation_id=?
                    AND subscription_id=? AND revision=? AND expires_at>?""",
                        (self.expires(), self.thread, self.key, self.revision, now),
                    ).rowcount
                    == 1
                )
            if not live_worker(c, worker_route(c, self.agent)):
                return False
            return (
                c.execute(
                    """UPDATE mcp_worker_routes SET expires_at=? WHERE agent_id=?
                   AND subscription_id=? AND revision=? AND expires_at>?""",
                    (self.expires(), self.agent, self.key, self.revision, now),
                ).rowcount
                == 1
            )

    def close(self):
        with self.events.database.connect() as c:
            if self.hosted:
                c.execute(
                    """UPDATE mcp_hosted_routes SET expires_at=0
                       WHERE subscription_id=? AND revision=?""",
                    (self.key, self.revision),
                )
            elif self.thread:
                # The expiry trigger clears the binding and retains the reservation.
                c.execute(
                    """UPDATE mcp_reply_routes SET expires_at=0
                       WHERE subscription_id=? AND revision=?""",
                    (self.key, self.revision),
                )
            else:
                c.execute(
                    "DELETE FROM mcp_worker_routes WHERE subscription_id=? AND revision=?",
                    (self.key, self.revision),
                )
