"""A trusted host owns the subscription. No callback credentials go through tools."""

import base64
import secrets
from datetime import UTC, datetime
from typing import Literal

from mcp import types
from pydantic import AwareDatetime, Field

from .bridge import SessionBridge, _read
from .receiver import EventReceiver, JobReceiver

EXTENSION = "io.modelcontextprotocol/events"
EVENT = "message.created"
JOB = "job.requested"


class _Events(types.Result):
    events: list[dict]


class _Manage(types.Request[dict, Literal["events/subscribe", "events/unsubscribe"]]):
    name_param = "name"
    params: dict = Field(repr=False)


class _Subscription(types.Result):
    id: str
    refresh_before: AwareDatetime
    cursor: None = None


async def available(sdk, event=EVENT) -> bool:
    """Check discovery before reserving a conversation or subscribing a Worker."""
    if EXTENSION not in (sdk.server_capabilities.extensions or {}):
        return False
    result = await sdk.session.send_request(types.Request(method="events/list", params={}), _Events)
    return any(
        row.get("name") == event and "webhook" in row.get("delivery", []) for row in result.events
    )


class _WebhookSubscription:
    """Register receive() on the trusted callback URL before calling subscribe()."""

    def __init__(self, target: str, callback_url: str, bridge: SessionBridge):
        if bridge.role != self.role:
            raise PermissionError("Use a bridge for the correct subscription role.")
        self._bridge = bridge
        self._session = None
        self._ticket = secrets.token_hex(16)
        self._id = target
        self._url = callback_url
        self._secret = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
        self._receiver = self.receiver(self._secret, target, self._notify)
        self.refresh_before = None

    def _notify(self, cid, mid, request_id=None):
        self._bridge.notify(cid, mid, ticket=self._ticket, request_id=request_id)

    def ticket(self, bridge, sdk, conversation_id):
        """Tie queued work to the exact verified connection and receiver lifetime."""
        if (
            sdk.session is not self._session
            or self._id != (bridge.agent_id if self.role == "worker" else conversation_id)
            or bridge.key != self._bridge.key
            or bridge.path != self._bridge.path
            or not self.refresh_before
            or datetime.now(UTC) >= self.refresh_before
        ):
            raise PermissionError("An active subscription on the original connection is required.")
        return self._ticket

    def receive(self, headers, body: bytes) -> tuple[int, bytes]:
        if self.refresh_before is not None and datetime.now(UTC) >= self.refresh_before:
            return 410, b""
        return self._receiver.receive(headers, body)

    def _params(self):
        return {
            "name": self.event,
            "arguments": {self.argument: self._id},
            "delivery": {"mode": "webhook", "url": self._url},
        }

    async def subscribe(self, sdk) -> datetime:
        if not self._secret or self.refresh_before is not None:
            raise RuntimeError("Use a fresh subscription for a new task.")
        if not await available(sdk, self.event):
            raise PermissionError("Task notifications are unavailable for this connection.")
        return await self._register(sdk)

    async def refresh(self, sdk) -> datetime:
        if not self._secret or not self.refresh_before or datetime.now(UTC) >= self.refresh_before:
            raise RuntimeError("No active subscription to renew.")
        self.ticket(self._bridge, sdk, self._id)
        return await self._register(sdk)

    async def _register(self, sdk) -> datetime:
        await self._bridge._identity(sdk)
        params = self._params()
        params["delivery"]["secret"] = self._secret
        result = await sdk.session.send_request(
            _Manage(method="events/subscribe", params=params), _Subscription
        )
        if result.refresh_before <= datetime.now(UTC):
            raise ValueError("Subscription already expired.")
        self._session = sdk.session
        self._receiver.activate(result.id)
        self.refresh_before = result.refresh_before
        return self.refresh_before

    async def unsubscribe(self, sdk):
        # Stop accepting immediately, even if cancellation needs to be retried.
        if self._session is None or self._session is not sdk.session:
            raise PermissionError("Use the original connection to stop this subscription.")
        self._receiver.close()
        self._bridge.discard_pending(self._ticket)
        self._secret = None
        self.refresh_before = None
        await sdk.session.send_request(
            _Manage(method="events/unsubscribe", params=self._params()), types.EmptyResult
        )


class TaskSubscription(_WebhookSubscription):
    """Subscribe to replies on a single requester conversation."""

    role, event, argument, receiver = "requester", EVENT, "conversation_id", EventReceiver

    def __init__(self, conversation_id: str, callback_url: str, bridge: SessionBridge):
        super().__init__(conversation_id, callback_url, bridge)


class JobSubscription(_WebhookSubscription):
    """Subscribe to initial requests and follow-ups for the connected Worker."""

    role, event, argument, receiver = "worker", JOB, "agent_id", JobReceiver

    def __init__(self, callback_url: str, bridge: SessionBridge):
        super().__init__(bridge.agent_id, callback_url, bridge)

    def pending(self, sdk):
        """After a signed callback, read local IDs without polling the server."""
        ticket = self.ticket(self._bridge, sdk, None)
        with self._bridge._db() as db:
            return [
                cid
                for (cid,) in db.execute(
                    """SELECT cid FROM events WHERE scope=? AND ticket=? AND state='pending'
                   GROUP BY cid ORDER BY MIN(mid)""",
                    (self._bridge.key, ticket),
                )
            ]

    async def verify(self, sdk, conversation_id: str) -> bool:
        """Answer the system probe without invoking a model or creating a chat."""
        bridge, cid = self._bridge, conversation_id
        ticket = self.ticket(bridge, sdk, cid)
        with bridge._db() as db:
            row = db.execute(
                """SELECT mid, request_id FROM events WHERE scope=? AND cid=? AND ticket=?
                   AND state='pending' ORDER BY mid LIMIT 1""",
                (bridge.key, cid, ticket),
            ).fetchone()
        if not row or not row[1]:
            raise PermissionError("No signed check on this connection.")
        mid, request_id = row
        await bridge._message(sdk, cid, mid, False, request_id, probe=True)
        self.ticket(bridge, sdk, cid)
        result = await _read(sdk, "reply", request_id=request_id, result="Connection received.")
        if not result["received"] or result["message"]["in_reply_to_message_id"] != mid:
            raise PermissionError("No linked verification reply.")
        with bridge._db() as db:
            db.execute(
                "UPDATE events SET state='done' WHERE scope=? AND cid=? AND mid=? AND ticket=?",
                (bridge.key, cid, mid, ticket),
            )
        status = await _read(sdk, "worker_request_status")
        return (
            status["agent_id"] == bridge.agent_id
            and status["delivery"].get("mode") == "events"
            and status["communication_ready"]
        )
