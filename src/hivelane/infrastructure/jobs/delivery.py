import asyncio
import logging
import time
import urllib.error
import urllib.request
from contextlib import suppress
from pathlib import Path
from threading import Lock
from uuid import uuid4

from hivelane.adapters.delivery.claude import RateLimited
from hivelane.adapters.delivery.grok import ConfigurationError, load_endpoint, send_webhook
from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.infrastructure.secrets import EndpointStore
from hivelane.modules.commerce import turns
from hivelane.modules.hosted import events as hosted_events
from hivelane.modules.messaging import turn_billing
from hivelane.modules.messaging.event_routes import EVENT_PREFIX, StreamResult
from hivelane.modules.messaging.repository import (
    CONNECTION_CHECK_AGENT_ID,
    REPLY_TIMEOUT_SECONDS,
    attachment_metadata,
    delivery_binding,
)

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
MAX_QUEUE_AGE = 24 * 60 * 60


def _deadline(event):
    limit = (
        REPLY_TIMEOUT_SECONDS
        if event["initiator_id"] == CONNECTION_CHECK_AGENT_ID
        else MAX_QUEUE_AGE
    )
    return event["created_at"] + limit


class DispatchCancelled(Exception):
    pass


class DeliveryWorker:
    def __init__(
        self,
        database: Database,
        config_path: Path | None,
        sender=send_webhook,
        *,
        approved_urls=(),
        events=None,
        concurrency=2,
    ):
        if type(concurrency) is not int or not 1 <= concurrency <= 8:
            raise ValueError("Expected 1 to 8 delivery workers")
        # SQLite still admits a single writer. Queue sibling slots in process to
        # avoid busy-handler sleeps and serialize updates to the fairness cursor.
        # Keep authorization reads and external calls outside this lock.
        self._writes = Lock()
        self.concurrency = concurrency
        self.events = events
        self.next_cleanup = 0
        self.prefer_hosted = True
        self.approved_urls = approved_urls
        self.database = database
        self.config_path = config_path
        self.sender = sender

    def claim(self):
        if self.config_path is None:
            return None
        with self._writes, self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = time.time()
            if self.events and now >= self.next_cleanup:
                self.events.purge(connection, now)
                self.next_cleanup = now + 60
            # Alternate queues under sustained load. A hosted notification never
            # completes a task or releases funds, even when the callback fails.
            if self.events and self.prefer_hosted:
                candidate = hosted_events.claim(connection, now, MAX_ATTEMPTS)
                if candidate:
                    self.prefer_hosted = False
                    return candidate
            routes = None
            unavailable = False
            # Bound the work per write transaction even after a large route change.
            rows = connection.execute(
                """SELECT d.*,m.conversation_id,m.text,m.requires_response,
                       m.in_reply_to_message_id,c.initiator_id,c.client_request_id,c.service_id,c.service_withdrawn
                       FROM deliveries d JOIN messages m ON m.id=d.message_id
                       JOIN conversations c ON c.id=m.conversation_id
                       WHERE ((d.status='pending' AND d.next_attempt_at<=?)
                          OR (d.status='in_flight' AND d.lease_until<?))
                       AND NOT EXISTS(SELECT 1 FROM deliveries busy
                          WHERE busy.recipient_id=d.recipient_id AND busy.status='in_flight'
                          AND busy.lease_until>?)
                       AND NOT EXISTS(SELECT 1 FROM hosted_attempts h
                          WHERE h.agent_id=d.recipient_id AND h.outcome='in_flight'
                          AND h.started_at>?)
                       ORDER BY d.created_at,d.message_id LIMIT 100""",
                (now, now, now, now - 60),
            ).fetchall()
            for row in rows:
                if row["status"] == "in_flight":
                    connection.execute(
                        """UPDATE delivery_attempts SET finished_at=?,error='lease_expired'
                           WHERE id=? AND finished_at IS NULL""",
                        (now, row["lease_token"]),
                    )
                is_event = (row["endpoint_key"] or "").startswith(EVENT_PREFIX)
                if routes is None and not is_event and not unavailable:
                    try:
                        routes = EndpointStore(
                            self.config_path, self.approved_urls
                        ).delivery_routes()
                    except DomainError as error:
                        if error.status_code != 503:
                            raise
                        # Agent-wide Routine settings can recover independently of Events.
                        unavailable = True
                        logger.warning("Routine configuration unavailable, deferring delivery")
                bound = (row["endpoint_key"], row["endpoint_revision"], row["reply_grant"])
                if row["worker_started_at"] is not None or row["worker_failed_at"] is not None:
                    status, reason = "failed", "receipt_missing_after_progress"
                elif row["attempts"] >= MAX_ATTEMPTS:
                    status, reason = "failed", "attempts_exhausted"
                elif now >= _deadline(row) or turn_billing.expired(connection, row["message_id"]):
                    status, reason = "expired", "queue_timeout"
                elif unavailable and not is_event:
                    connection.execute(
                        """UPDATE deliveries SET status='pending',next_attempt_at=?,
                           last_error='configuration_missing_or_invalid',lease_until=NULL,
                           lease_token=NULL WHERE id=?""",
                        (now + 30, row["id"]),
                    )
                    continue
                elif (
                    delivery_binding(
                        connection,
                        routes or {},
                        row,
                        row["recipient_id"],
                        row["requester_grant"],
                        requires_response=row["requires_response"],
                    )
                    != bound
                ):
                    status, reason = "expired", "route_changed"
                else:
                    break
                connection.execute(
                    """UPDATE deliveries SET status=?,last_error=?,lease_until=NULL,lease_token=NULL
                       WHERE id=?""",
                    (status, reason, row["id"]),
                )
                turns.release(connection, f"agent:{row['message_id']}")
            else:
                if self.events and not self.prefer_hosted:
                    return hosted_events.claim(connection, now, MAX_ATTEMPTS)
                return None
            self.prefer_hosted = True
            event = dict(row)
            event["attachments"] = attachment_metadata(
                connection,
                event["message_id"],
                event["conversation_id"],
            )
            event["lease_token"] = str(uuid4())
            event["attempts"] += 1
            connection.execute(
                """UPDATE deliveries SET status='in_flight',attempts=?,lease_until=?,lease_token=?
                   WHERE id=?""",
                (event["attempts"], now + 60, event["lease_token"], event["id"]),
            )
            connection.execute(
                "INSERT INTO delivery_attempts(id,delivery_id,attempt,started_at) VALUES(?,?,?,?)",
                (event["lease_token"], event["id"], event["attempts"], now),
            )
            return event

    def _still_authorized(self, event):
        # A listing or grant can be withdrawn while the endpoint is being loaded.
        # Read a fresh snapshot immediately before I/O, never hold a lock over HTTP.
        with self.database.connect() as c:
            c.execute("BEGIN")
            row = c.execute(
                """SELECT t.*,d.requester_grant FROM deliveries d
                   JOIN messages m ON m.id=d.message_id
                   JOIN conversations t ON t.id=m.conversation_id
                   WHERE d.id=? AND d.status='in_flight' AND d.lease_token=?
                   AND d.lease_until>?""",
                (event["id"], event["lease_token"], time.time()),
            ).fetchone()
            if not row or turn_billing.expired(c, event["message_id"]):
                return False
            routes = (
                {}
                if event["endpoint_key"].startswith(EVENT_PREFIX)
                else EndpointStore(self.config_path, self.approved_urls).delivery_routes()
            )
            return delivery_binding(
                c,
                routes,
                row,
                event["recipient_id"],
                row["requester_grant"],
                requires_response=event["requires_response"],
            ) == (event["endpoint_key"], event["endpoint_revision"], event["reply_grant"])

    def _dispatch(self, event, is_event):
        if is_event:
            if not self.events or not self._still_authorized(event):
                raise DispatchCancelled
            return self.events.send(event)
        else:
            url, token = load_endpoint(
                self.config_path,
                event["endpoint_key"],
                revision=event["endpoint_revision"],
                approved_urls=self.approved_urls,
            )
            if not self._still_authorized(event):
                raise DispatchCancelled
            return self.sender(
                url,
                token,
                {
                    "type": "message.created",
                    **({"service_id": event["service_id"]} if event["service_id"] else {}),
                    "request_id": event["id"],
                    "conversation_id": event["conversation_id"],
                    "message_id": event["message_id"],
                    "requires_response": bool(event["requires_response"]),
                    "in_reply_to_message_id": event["in_reply_to_message_id"],
                    "request": event["text"],
                    "attachments": event["attachments"],
                },
            )

    def run_once(self) -> bool:
        event = self.claim()
        if event is None:
            return False
        retry_after = 0.0
        status_code = None
        error = None
        try:
            is_event = event.get("hosted") or event["endpoint_key"].startswith(EVENT_PREFIX)
            status_code = (
                self.events.send_hosted(event)
                if event.get("hosted")
                else self._dispatch(event, is_event)
            )
            if status_code is StreamResult.WRITTEN:
                status_code = None  # ASGI send completed. There is no HTTP response per event.
            elif status_code is StreamResult.CLOSED:
                status_code = None
                raise DispatchCancelled
            elif status_code is None:
                error = "network_error"
            else:
                accepted = 200 <= status_code < 300 if is_event else status_code == 200
                error = None if accepted else f"http_{status_code}"
        except RateLimited as limited:
            status_code, error, retry_after = 429, "http_429", limited.retry_at
        except DispatchCancelled:
            error = "route_changed"
        except ConfigurationError:
            error = "configuration_missing_or_invalid"
        except (OSError, TimeoutError, urllib.error.URLError):
            error = "network_error"
        retryable = (
            error == "network_error"
            or (
                is_event
                and error is not None
                and status_code is not None
                and status_code not in (410, 413)
            )
            or status_code in (408, 429)
            or (status_code is not None and status_code >= 500)
        )
        status = (
            "expired"
            if error == "route_changed"
            else "accepted"
            if error is None
            else "pending"
            if retryable and event["attempts"] < MAX_ATTEMPTS
            else "failed"
        )
        retry_at = time.time() + 30 * 2 ** (event["attempts"] - 1)
        if retry_after and status == "pending":
            retry_at = max(retry_after, retry_at)
            # A delayed API call costs the owner a new cloud session. Never queue
            # a retry beyond the lifetime of the check or the customer's hold.
            if retry_at >= _deadline(event):
                status, retry_at = "failed", 0.0
        with self._writes, self.database.connect() as connection:
            if event.get("hosted"):
                hosted_events.finish(
                    connection,
                    event,
                    retry_at if status == "pending" else None,
                    status=status,
                    code=status_code,
                    error=error,
                )
                return True
            connection.execute(
                """UPDATE delivery_attempts SET finished_at=?,http_status=?,error=? WHERE id=?""",
                (time.time(), status_code, error, event["lease_token"]),
            )
            # A fast callback may already have set 'replied'; do not overwrite it.
            updated = connection.execute(
                """UPDATE deliveries SET
                   status=CASE WHEN ?='pending' AND (worker_started_at IS NOT NULL
                               OR worker_failed_at IS NOT NULL)
                               THEN 'failed' ELSE ? END,
                   http_status=?,last_error=?,next_attempt_at=?,
                   lease_until=NULL,lease_token=NULL WHERE id=? AND status='in_flight'
                   AND lease_token=? RETURNING status""",
                (
                    status,
                    status,
                    status_code,
                    error,
                    retry_at,
                    event["id"],
                    event["lease_token"],
                ),
            ).fetchone()
            if updated and updated["status"] in ("failed", "expired"):
                turns.release(connection, f"agent:{event['message_id']}")
        return True

    def _next_deadline(self):
        if self.config_path is None:
            return None
        with self.database.connect() as c:
            due = c.execute(
                """SELECT MIN(due) FROM (
                     SELECT MIN(next_attempt_at) AS due FROM deliveries WHERE status='pending'
                     UNION ALL
                     SELECT MIN(lease_until) FROM deliveries WHERE status='in_flight'
                     UNION ALL
                     SELECT MIN(next_attempt_at) FROM mcp_hosted_routes
                       WHERE next_attempt_at IS NOT NULL
                   )"""
            ).fetchone()[0]
            # A due row may be blocked behind another slot on this recipient.
            return max(time.time() + 0.1, due) if due is not None else None

    def _purge_expired(self):
        with self.database.connect() as c:
            self.events.purge(c, time.time())
        self.next_cleanup = time.time() + 60

    async def _wait_for_delivery(self, ready, deadline):
        while not ready.is_set():
            now = time.time()
            if deadline is not None and deadline <= now:
                return
            if self.next_cleanup <= now:
                # Expire stored credentials independently of outbox activity.
                await asyncio.to_thread(self._purge_expired)
                continue
            wake = self.next_cleanup if deadline is None else min(deadline, self.next_cleanup)
            with suppress(TimeoutError):
                await asyncio.wait_for(ready.wait(), timeout=wake - now)

    async def _on_commit(self, stopped, ready):
        while not stopped.is_set():
            # Arm before claiming so a concurrent commit cannot get lost.
            ready.clear()
            try:
                if await asyncio.to_thread(self.run_once):
                    continue
                deadline = await asyncio.to_thread(self._next_deadline)
                if not stopped.is_set():
                    await self._wait_for_delivery(ready, deadline)
            except Exception as error:
                logger.error("Delivery worker unavailable: %s", type(error).__name__)
                with suppress(TimeoutError):
                    await asyncio.wait_for(stopped.wait(), timeout=1)

    async def run(self, stopped: asyncio.Event):
        if getattr(self.events, "streams", None) is not None:
            with self.database.delivery_notifications() as ready:
                async with asyncio.TaskGroup() as group:
                    for _ in range(self.concurrency):
                        group.create_task(self._on_commit(stopped, ready))
                    await stopped.wait()
                    ready.set()
            return
        await asyncio.gather(*(self._drain(stopped) for _ in range(self.concurrency)))

    async def _drain(self, stopped):
        while not stopped.is_set():
            try:
                if await asyncio.to_thread(self.run_once):
                    continue
            except Exception as error:
                # Do not log exception text: network/configuration errors may contain secrets.
                logger.error("Delivery worker unavailable: %s", type(error).__name__)
            try:
                await asyncio.wait_for(stopped.wait(), timeout=0.5)
            except TimeoutError:
                pass
