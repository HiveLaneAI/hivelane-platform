"""A trusted host owns the subscription. No callback credentials go through tools."""

import base64
import secrets
from datetime import UTC, datetime
from typing import Literal

from mcp import types
from pydantic import AwareDatetime, Field

from .bridge import SessionBridge
from .receiver import EventReceiver

EXTENSION = "io.modelcontextprotocol/events"
EVENT = "message.created"


class _Events(types.Result):
    events: list[dict]


class _Manage(types.Request[dict, Literal["events/subscribe", "events/unsubscribe"]]):
    name_param = "name"
    params: dict = Field(repr=False)


class _Subscription(types.Result):
    id: str
    refresh_before: AwareDatetime
    cursor: None = None


async def available(sdk) -> bool:
    """Call before reserving the conversation for Events."""
    if EXTENSION not in (sdk.server_capabilities.extensions or {}):
        return False
    result = await sdk.session.send_request(types.Request(method="events/list", params={}), _Events)
    return any(
        row.get("name") == EVENT and "webhook" in row.get("delivery", []) for row in result.events
    )


class TaskSubscription:
    """Register receive() on the trusted callback URL before calling subscribe()."""

    def __init__(self, conversation_id: str, callback_url: str, bridge: SessionBridge):
        if bridge.role != "requester":
            raise PermissionError("Only requesters can subscribe to task replies.")
        self._bridge = bridge
        self._session = None
        self._ticket = secrets.token_hex(16)
        self._id = conversation_id
        self._url = callback_url
        self._secret = "whsec_" + base64.b64encode(secrets.token_bytes(32)).decode()
        self._receiver = EventReceiver(
            self._secret,
            conversation_id,
            lambda cid, mid: bridge.notify(cid, mid, ticket=self._ticket),
        )
        self.refresh_before = None

    def ticket(self, bridge, sdk, conversation_id):
        """Tie queued work to the exact verified connection and receiver lifetime."""
        if (
            sdk.session is not self._session
            or self._id != conversation_id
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
            "name": EVENT,
            "arguments": {"conversation_id": self._id},
            "delivery": {"mode": "webhook", "url": self._url},
        }

    async def subscribe(self, sdk) -> datetime:
        if not self._secret or self.refresh_before is not None:
            raise RuntimeError("Use a fresh subscription for a new task.")
        if not await available(sdk):
            raise PermissionError("Task notifications are unavailable for this connection.")
        return await self._register(sdk)

    async def refresh(self, sdk) -> datetime:
        if not self._secret or not self.refresh_before or datetime.now(UTC) >= self.refresh_before:
            raise RuntimeError("No active subscription to renew.")
        self.ticket(self._bridge, sdk, self._id)
        return await self._register(sdk)

    async def _register(self, sdk) -> datetime:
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
        if self._session is not None and self._session is not sdk.session:
            raise PermissionError("Use the original connection to stop this subscription.")
        self._receiver.close()
        self._bridge.discard_pending(self._ticket)
        self._secret = None
        self.refresh_before = None
        await sdk.session.send_request(
            _Manage(method="events/unsubscribe", params=self._params()), types.EmptyResult
        )
