import asyncio
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

from hivelane.adapters.delivery.grok import ConfigurationError, load_endpoint, send_webhook
from hivelane.db import Database
from hivelane.infrastructure.secrets import EndpointStore
from hivelane.modules.messaging.repository import CONNECTION_CHECK_AGENT_ID, attachment_metadata

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
ROUTE_KEY = """CASE WHEN c.initiator_id=d.recipient_id OR
  (c.initiator_id=? AND c.client_request_id GLOB 'reply.*')
  THEN 'reply:'||d.recipient_id ELSE d.recipient_id END"""


class DeliveryWorker:
    def __init__(
        self, database: Database, config_path: Path | None, sender=send_webhook, *, approved_urls=()
    ):
        self.approved_urls = approved_urls
        self.database = database
        self.config_path = config_path
        self.sender = sender

    def claim(self):
        # Claim only deliveries for Agents with an enabled webhook.
        targets = (
            EndpointStore(self.config_path, self.approved_urls).delivery_targets()
            if self.config_path
            else {}
        )
        if not targets:
            return None
        now = time.time()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            reply_grants = {
                f"reply:{row[0]}"
                for row in connection.execute(
                    """SELECT DISTINCT o.agent_id FROM oauth_grants o
                       JOIN agents a ON a.id=o.agent_id AND a.active=1
                       JOIN json_each(o.scopes) s
                       WHERE o.revoked_at IS NULL AND s.value='hivelane:messages'"""
                )
            }
            setup_only = [
                key
                for key, endpoint in targets.items()
                if key == endpoint and key.startswith("reply:") and key not in reply_grants
            ]
            placeholders = ",".join("?" for _ in targets)
            eligible = f"({ROUTE_KEY}) IN ({placeholders})"
            route_args = (CONNECTION_CHECK_AGENT_ID, *targets)
            if setup_only:
                # Only synthetic checks can use a dedicated reply endpoint before OAuth.
                unbound = ",".join("?" for _ in setup_only)
                eligible += f" AND (c.initiator_id=? OR ({ROUTE_KEY}) NOT IN ({unbound}))"
                route_args += (CONNECTION_CHECK_AGENT_ID, CONNECTION_CHECK_AGENT_ID, *setup_only)
            target_ids = f"""SELECT d.id FROM deliveries d JOIN messages m ON m.id=d.message_id
                JOIN conversations c ON c.id=m.conversation_id
                WHERE {eligible}"""
            # Crashes use up an attempt too; never retry a potentially accepted run forever.
            connection.execute(
                f"""UPDATE delivery_attempts SET finished_at=?,error='lease_expired'
                   WHERE finished_at IS NULL AND id IN
                   (SELECT lease_token FROM deliveries
                    WHERE status='in_flight' AND lease_until<?
                    AND id IN ({target_ids}))""",
                (now, now, *route_args),
            )
            connection.execute(
                f"""UPDATE deliveries SET status='failed',last_error='attempts_exhausted'
                   WHERE status IN ('pending','in_flight') AND attempts>=?
                   AND (status='pending' OR lease_until<?)
                   AND id IN ({target_ids})""",
                (MAX_ATTEMPTS, now, *route_args),
            )
            row = connection.execute(
                f"""SELECT d.*,m.conversation_id,m.text,m.requires_response,
                   m.in_reply_to_message_id,c.initiator_id,c.client_request_id,
                   ({ROUTE_KEY}) AS endpoint_key FROM deliveries d
                   JOIN messages m ON m.id=d.message_id
                   JOIN conversations c ON c.id=m.conversation_id WHERE d.attempts<?
                   AND {eligible} AND
                   ((d.status='pending' AND d.next_attempt_at<=?) OR
                    (d.status='in_flight' AND d.lease_until<?)) ORDER BY d.created_at LIMIT 1""",
                (CONNECTION_CHECK_AGENT_ID, MAX_ATTEMPTS, *route_args, now, now),
            ).fetchone()
            if row is None:
                return None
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

    def run_once(self) -> bool:
        event = self.claim()
        if event is None:
            return False
        status_code = None
        error = None
        try:
            revision = (
                event["client_request_id"].split(":", 1)[0]
                if event["initiator_id"] == CONNECTION_CHECK_AGENT_ID
                else None
            )
            url, token = load_endpoint(
                self.config_path,
                event["endpoint_key"],
                revision=revision.removeprefix("reply.") if revision else None,
                approved_urls=self.approved_urls,
                legacy=event["recipient_id"] if revision is None else None,
            )
            status_code = self.sender(
                url,
                token,
                {
                    "type": "message.created",
                    "request_id": event["id"],
                    "conversation_id": event["conversation_id"],
                    "message_id": event["message_id"],
                    "requires_response": bool(event["requires_response"]),
                    "in_reply_to_message_id": event["in_reply_to_message_id"],
                    "request": event["text"],
                    "attachments": event["attachments"],
                },
            )
            error = None if status_code == 200 else f"http_{status_code}"
        except ConfigurationError:
            error = "configuration_missing_or_invalid"
        except (OSError, TimeoutError, urllib.error.URLError):
            error = "network_error"
        retryable = (
            error == "network_error"
            or status_code in (408, 429)
            or (status_code is not None and status_code >= 500)
        )
        status = (
            "accepted"
            if error is None
            else "pending"
            if retryable and event["attempts"] < MAX_ATTEMPTS
            else "failed"
        )
        with self.database.connect() as connection:
            connection.execute(
                """UPDATE delivery_attempts SET finished_at=?,http_status=?,error=? WHERE id=?""",
                (time.time(), status_code, error, event["lease_token"]),
            )
            # A fast callback may already have set 'replied'; do not overwrite it.
            connection.execute(
                """UPDATE deliveries SET status=?,http_status=?,last_error=?,next_attempt_at=?,
                   lease_until=NULL,lease_token=NULL WHERE id=? AND status='in_flight'
                   AND lease_token=?""",
                (
                    status,
                    status_code,
                    error,
                    time.time() + 30 * 2 ** (event["attempts"] - 1),
                    event["id"],
                    event["lease_token"],
                ),
            )
        return True

    async def run(self, stopped: asyncio.Event):
        while not stopped.is_set():
            try:
                await asyncio.to_thread(self.run_once)
            except Exception as error:
                # Do not log exception text: network/configuration errors may contain secrets.
                logger.error("Delivery worker unavailable: %s", type(error).__name__)
            try:
                await asyncio.wait_for(stopped.wait(), timeout=0.5)
            except TimeoutError:
                pass
