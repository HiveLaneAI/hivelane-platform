"""Request-scoped delivery for the MCP Events push profile."""

import asyncio
import json
import re
import secrets

from mcp import MCPError, types
from starlette.datastructures import Headers

VERSION = "2026-07-28"
METHOD = "events/stream"
SUBSCRIPTION = "io.modelcontextprotocol/subscriptionId"
WRITE_STATE = "hivelane.event_writes"
WRITE_TIMEOUT = 5
FRAME_END = re.compile(rb"\r?\n\r?\n")


def _stream_request(scope):
    if scope["type"] != "http" or scope["method"] != "POST":
        return False
    headers = Headers(scope=scope)
    return headers.get("mcp-protocol-version") == VERSION and headers.get("mcp-method") == METHOD


class _Writes:
    """One outstanding event per POST. A pending SDK send can also be dropped."""

    def __init__(self):
        self.closed = False
        self.pending = None

    def expect(self, event_id, request_id):
        if self.closed or self.pending is not None or not event_id:
            raise OSError("No available event stream")
        self.event_id = event_id
        self.request_id = request_id
        self.buffer = b""
        self.pending = asyncio.get_running_loop().create_future()
        return self.pending

    def close(self):
        self.closed = True
        if self.pending is not None and not self.pending.done():
            self.pending.set_result(False)

    def written(self, body):
        if self.pending is None or self.pending.done():
            return
        # The SDK writes a single data line per SSE frame. Middleware can
        # split a frame, so wait for its empty line before confirming it.
        self.buffer += body
        if len(self.buffer) > 65536:
            self.close()
            return
        *frames, self.buffer = FRAME_END.split(self.buffer)
        for frame in frames:
            for line in frame.splitlines():
                if not line.startswith(b"data:"):
                    continue
                try:
                    item = json.loads(line[5:])
                    if (
                        item["method"] == "notifications/events/event"
                        and item["params"]["eventId"] == self.event_id
                        and item["params"]["_meta"][SUBSCRIPTION] == self.request_id
                    ):
                        self.pending.set_result(True)
                        return
                except (ValueError, KeyError, TypeError):
                    continue


class ConfirmEventWrites:
    """Observe the outer ASGI send, beyond the SDK and Starlette memory queues."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not _stream_request(scope):
            return await self.app(scope, receive, send)
        writes = scope[WRITE_STATE] = _Writes()

        async def read():
            message = await receive()
            if message["type"] == "http.disconnect":
                writes.close()
            return message

        async def write(message):
            try:
                await send(message)
            except OSError:
                writes.close()
                raise
            if message["type"] == "http.response.body":
                writes.written(message.get("body", b""))
                if not message.get("more_body", False):
                    writes.close()

        try:
            await self.app(scope, read, write)
        finally:
            writes.close()


def route_streams(json_app, stream_app):
    """Select SSE only for a modern stream request. Both SDK apps enforce OAuth,
    transport security, body limits and agreement between headers and JSON-RPC.
    """

    async def dispatch(scope, receive, send):
        app = stream_app if _stream_request(scope) else json_app
        return await app(scope, receive, send)

    return dispatch


class EventStream:
    """Write notifications only on the originating POST's response stream."""

    def __init__(self, ctx, heartbeat_ms=None, cursor=None):
        if ctx.protocol_version != VERSION or ctx.method != METHOD or ctx.request_id is None:
            raise MCPError(-32601, "Method not found")
        # The random continuity tag identifies a reconnect. A fresh position starts
        # on every POST. Neither part confers any grant or delivery permission.
        self.channel = (
            cursor.split(".")[0]
            if re.fullmatch(r"[a-f0-9]{48}\.[a-f0-9]{32}", cursor or "")
            else secrets.token_hex(24)
        )
        self.cursor = self.channel + "." + secrets.token_hex(16)
        self.ctx = ctx
        self.meta = {SUBSCRIPTION: ctx.request_id}
        self.heartbeat_ms = 30_000 if heartbeat_ms is None else max(1000, min(30_000, heartbeat_ms))

    async def _notify(self, kind, params):
        # The SDK routes an unscoped notification to the connection, which
        # cannot carry events in stateless HTTP.
        await self.ctx.session.send_notification(
            types.JSONRPCNotification(
                jsonrpc="2.0",
                method="notifications/events/" + kind,
                params={**params, "_meta": self.meta},
            ),
            related_request_id=self.ctx.request_id,
        )

    async def active(self, truncated=False):
        await self._notify(
            "active",
            {"cursor": self.cursor, "truncated": truncated, "heartbeatMs": self.heartbeat_ms},
        )

    async def heartbeat(self):
        await self._notify("heartbeat", {"cursor": self.cursor})

    async def event(self, occurrence):
        writes = self.ctx.request.scope.get(WRITE_STATE)
        if writes is None:
            raise OSError("Cannot verify event writes")
        receipt = writes.expect(occurrence.get("eventId"), self.ctx.request_id)
        try:
            async with asyncio.timeout(WRITE_TIMEOUT):
                self.cursor = self.channel + "." + secrets.token_hex(16)
                await self._notify("event", {**occurrence, "cursor": self.cursor})
                if not await receipt:
                    raise OSError("Event stream closed before delivery")
        except TimeoutError:
            writes.close()
            raise OSError("Event stream write timed out") from None
        finally:
            writes.pending = None
            writes.buffer = b""

    async def terminated(self, code=-32024, message="Forbidden"):
        await self._notify("terminated", {"error": {"code": code, "message": message}})

    def result(self):
        return {"resultType": "complete", "_meta": self.meta}
