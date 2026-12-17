"""Webhook profile of MCP Events. Credentials never enter MCP tool arguments."""

import json
import secrets
import time
from datetime import UTC, datetime
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from mcp import MCPError, types
from mcp.server.extension import Extension, MethodBinding
from mcp.shared.inbound import decode_header_value
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from hivelane.errors import DomainError
from hivelane.modules.messaging.event_routes import EVENT_PREFIX, permitted
from hivelane.security import token_digest

from .event_webhook import CallbackEndpointError, EventWebhook

NAME = "message.created"
MAX_ACTIVE = 64
TTL = 86400
ROTATION_WINDOW = 300
VERIFY_TTL = 3600


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, UTC).isoformat().replace("+00:00", "Z")


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str = Field(min_length=1, max_length=100)


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=2048, repr=False)
    mode: str = "webhook"


class SignedTarget(Target):
    mode: str
    secret: str = Field(max_length=94, repr=False)


class Stop(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    meta: dict | None = Field(default=None, alias="_meta")
    name: str
    arguments: Filter
    delivery: Target


class Subscribe(Stop):
    delivery: SignedTarget
    cursor: str | None = None
    max_age_ms: int | None = Field(default=None, ge=0, le=2**53 - 1, alias="maxAgeMs")
    ttl_ms: int | None = Field(default=None, ge=0, le=2**53 - 1, alias="ttlMs")


DESCRIPTOR = {
    "name": NAME,
    "description": "A new message from the specialist on one task you started through this "
    "connection. Use history to read the saved message.",
    "delivery": ["webhook"],
    "inputSchema": Filter.model_json_schema(),
    "payloadSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["conversation_id", "message_id", "request_id"],
        "properties": {
            "conversation_id": {"type": "string"},
            "message_id": {"type": "integer"},
            "request_id": {"type": "string"},
        },
    },
}


def forbidden():
    return MCPError(-32024, "Reply notification access required for this task")


def allowed(row):
    return (
        row["setup_purpose"] in ("requester", "both")
        and row["manage_reply_notifications"]
        and {"hivelane:messages", "hivelane:discover"} <= set(row["granted_scopes"])
    )


class ReplyEvents(Extension):
    identifier = "io.modelcontextprotocol/events"
    allowed = staticmethod(allowed)

    def __init__(self, client, configuration):
        self.client = client
        self.database = client.oauth.database
        self.cipher = Fernet(configuration.mcp_event_key)
        self.webhook = EventWebhook(configuration.mcp_event_callbacks)

    def methods(self):
        return (
            MethodBinding("events/list", types.PaginatedRequestParams, self.handle),
            MethodBinding("events/subscribe", Subscribe, self.handle),
            MethodBinding("events/unsubscribe", Stop, self.handle),
        )

    @staticmethod
    async def advertise(ctx, call_next):
        result = await call_next(ctx)
        # OpenAI's webhook profile uses the earlier top-level capability. The SDK
        # separately advertises the official extension on the modern wire.
        if ctx.method in ("initialize", "server/discover"):
            result["capabilities"]["events"] = {}
        return result

    async def handle(self, ctx, params):
        caps = ctx.session.client_capabilities
        beta = bool(caps and caps.extensions and self.identifier in caps.extensions)
        if ctx.protocol_version == "2026-07-28" and ctx.method != "events/list":
            if decode_header_value(ctx.request.headers.get("mcp-name")) != params.name:
                raise MCPError(-32020, "Mcp-Name must match event name")
        try:
            return await run_in_threadpool(self._handle, ctx.method, params, beta)
        except DomainError as exc:
            if exc.status_code == 429:
                raise MCPError(
                    -32025, "Too many subscription requests", {"limit": "rate"}
                ) from None
            raise forbidden() from None
        except CallbackEndpointError as exc:
            raise MCPError(
                -32027 if beta else -32015, "Callback verification failed", {"reason": exc.reason}
            ) from None
        except (InvalidToken, ValueError):
            raise MCPError(-32602, "Invalid subscription parameters") from None

    def _handle(self, method, params, beta):
        row = self.client.grant()
        if method == "events/list":
            if params.cursor is not None:
                raise MCPError(-32602, "No further event pages")
            return {"events": [DESCRIPTOR] if allowed(row) else []}
        if not allowed(row):
            raise forbidden()
        if params.name != NAME:
            raise MCPError(-32023, "Event not found", {"kind": "event"})
        if params.delivery.mode != "webhook":
            raise MCPError(
                -32026, "Only webhook delivery is available", {"feature": "deliveryMode"}
            )
        grant, agent = row["grant_id"], row["agent_id"]
        url = params.delivery.url
        thread = params.arguments.conversation_id
        key = "sub_" + token_digest(json.dumps([grant, url, NAME, thread]))
        self.client.oauth.rate_limit("mcp-events:" + grant, 120, 60)
        if method == "events/unsubscribe":
            with self.database.connect() as c:
                # The keyed update is an idempotent no-op for unknown subscriptions.
                if not c.execute(
                    "SELECT 1 FROM mcp_reply_routes WHERE conversation_id=? AND grant_id=?",
                    (thread, grant),
                ).fetchone():
                    raise forbidden()
                c.execute(
                    """UPDATE mcp_reply_routes SET expires_at=0
                             WHERE conversation_id=? AND grant_id=?
                             AND (subscription_id=? OR subscription_id IS NULL OR expires_at<=?)""",
                    (thread, grant, key, time.time()),
                )
            return {}

        secret = params.delivery.secret
        target_hash = token_digest(json.dumps([grant, url]))
        with self.database.connect() as c:
            c.execute("BEGIN")
            generation, _ = self._current(c, thread, grant, agent, key)
            verified_at = c.execute(
                """SELECT MAX(verified_at) FROM mcp_reply_routes
                WHERE grant_id=? AND target_hash=? AND expires_at>?""",
                (grant, target_hash, time.time()),
            ).fetchone()[0]
        self.webhook.validate(url, secret)
        if not verified_at or verified_at <= time.time() - VERIFY_TTL:
            # Never hold the write lock over the challenge. Consent, quota and
            # subscription generation are rechecked after network I/O.
            self.client.oauth.rate_limit("event-callback:" + urlsplit(url).hostname, 300, 60)
            self.webhook.verify(key, url, secret)
            verified_at = time.time()
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            version, current = self._current(c, thread, grant, agent, key)
            if version != generation:
                raise forbidden()
            now = time.time()
            ttl = TTL if params.ttl_ms is None else min(TTL, max(60, params.ttl_ms / 1000))
            expires = now + ttl
            revision = secrets.token_hex(16)
            previous = rotate_until = None
            if current:
                revision = current["revision"]
                beta = current["beta"]
                previous, rotate_until = current["previous_key"], current["rotate_until"]
                if self._open(current)[1] != secret:
                    previous = current["sealed_target"]
                    rotate_until = now + ROTATION_WINDOW
            sealed = self.cipher.encrypt(json.dumps([key, url, secret]).encode())
            c.execute(
                """UPDATE mcp_reply_routes SET subscription_id=?, revision=?,
                         sealed_target=?,target_hash=?,verified_at=?,expires_at=?,
                         previous_key=?,rotate_until=?,beta=?,generation=generation+1
                         WHERE conversation_id=? AND grant_id=?""",
                (
                    key,
                    revision,
                    sealed,
                    target_hash,
                    verified_at,
                    expires,
                    previous,
                    rotate_until,
                    beta,
                    thread,
                    grant,
                ),
            )
        return {
            "id": key,
            "refreshBefore": iso(expires),
            "cursor": None,
            "truncated": params.cursor is not None,
        }

    @staticmethod
    def _current(c, thread, grant, agent, key):
        if not permitted(c, thread, grant, agent):
            raise forbidden()
        reservation = c.execute(
            "SELECT * FROM mcp_reply_routes WHERE conversation_id=? AND grant_id=?", (thread, grant)
        ).fetchone()
        if not reservation:
            raise forbidden()
        current = reservation if (reservation["expires_at"] or 0) > time.time() else None
        if current and current["subscription_id"] != key:
            raise MCPError(
                -32025,
                "This task already has a reply destination",
                {"limit": "destinationsPerTask", "max": 1},
            )
        if (
            not current
            and c.execute(
                "SELECT count(*) FROM mcp_reply_routes WHERE grant_id=? AND expires_at>?",
                (grant, time.time()),
            ).fetchone()[0]
            >= MAX_ACTIVE
        ):
            raise MCPError(
                -32025,
                "Too many active subscriptions",
                {"limit": "subscriptions", "max": MAX_ACTIVE},
            )
        return reservation["generation"], current

    def _open(self, row, field="sealed_target"):
        key, url, secret = json.loads(self.cipher.decrypt(row[field]))
        if key != row["subscription_id"]:
            raise InvalidToken()
        return url, secret

    def send(self, delivery):
        key = delivery["endpoint_key"].removeprefix(EVENT_PREFIX)
        with self.database.connect() as c:
            c.execute("BEGIN")
            row = c.execute(
                """SELECT * FROM mcp_reply_routes WHERE subscription_id=? AND revision=?
                         AND conversation_id=? AND expires_at>?""",
                (key, delivery["endpoint_revision"], delivery["conversation_id"], time.time()),
            ).fetchone()
            if not row or not permitted(
                c, row["conversation_id"], row["grant_id"], delivery["recipient_id"]
            ):
                return 410
        data = {
            "conversation_id": row["conversation_id"],
            "message_id": delivery["message_id"],
            "request_id": delivery["id"],
        }
        event = {
            # Anchor the occurrence to the source message. The extension's
            # webhook-id comes independently from the outbox delivery UUID.
            "eventId": "evt_"
            + token_digest(json.dumps([NAME, row["conversation_id"], delivery["message_id"]])),
            "name": NAME,
            "timestamp": iso(delivery["created_at"]),
            "data": data,
            "cursor": None,
        }
        try:
            url, secret = self._open(row)
            previous = None
            if row["previous_key"] and row["rotate_until"] > time.time():
                previous = self._open(row, "previous_key")[1]
            status = self.webhook.send(
                key,
                url,
                secret,
                event,
                webhook_id="msg_" + delivery["id"] if row["beta"] else None,
                previous_secret=previous,
            )
        except CallbackEndpointError as exc:
            raise OSError("Event callback failed") from exc
        except (InvalidToken, ValueError):
            return 410
        return status

    @staticmethod
    def purge(c, now):
        c.execute("UPDATE mcp_reply_routes SET expires_at=0 WHERE expires_at<=?", (now,))
        c.execute(
            """UPDATE mcp_reply_routes SET previous_key=NULL,rotate_until=NULL
                     WHERE rotate_until<=?""",
            (now,),
        )
