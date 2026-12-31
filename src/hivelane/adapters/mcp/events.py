"""Webhook and push profiles of MCP Events. Credentials never enter MCP tool arguments."""

import json
import secrets
import time
from contextvars import ContextVar
from datetime import UTC, datetime
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from mcp import MCPError, types
from mcp.server.extension import Extension, MethodBinding
from mcp.shared.inbound import decode_header_value
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from hivelane.errors import DomainError
from hivelane.modules.hosted import events as hosted_queue
from hivelane.modules.messaging.event_routes import (
    EVENT_PREFIX,
    StreamResult,
    job_binding,
    job_check_key,
    job_grant,
    job_state,
    live_worker,
    permitted,
    worker_route,
)
from hivelane.security import token_digest

from . import hosted_events
from .event_guidance import EVENT_RESULT, REPLY_SETUP, reply_setup
from .event_webhook import CallbackEndpointError, EventWebhook
from .push import PushStreams
from .stream_transport import VERSION as PUSH_VERSION

# A grant can be shared by a legacy tools client and a modern push connection.
# A client may first advertise Events when its native subscription tool loads.
# Treat this optional hint separately from authorization and active routing.
_event_profile = ContextVar("mcp_event_profile", default=(False, False))

NAME = "message.created"
JOB = "job.requested"
MAX_ACTIVE = 64
TTL = 86400
ROTATION_WINDOW = 300
VERIFY_TTL = 3600


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, UTC).isoformat().replace("+00:00", "Z")


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: str = Field(min_length=1, max_length=100)


class JobFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_id: str = Field(min_length=1, max_length=100)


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
    arguments: Filter | JobFilter | hosted_events.RequestFilter | hosted_events.TaskFilter
    delivery: Target


class Stream(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    meta: dict | None = Field(default=None, alias="_meta")
    name: str
    arguments: Filter | JobFilter | hosted_events.RequestFilter | hosted_events.TaskFilter
    cursor: str | None = None
    max_age_ms: int | None = Field(default=None, ge=0, le=2**53 - 1, alias="maxAgeMs")
    heartbeat_ms: int | None = Field(default=None, ge=0, le=2**53 - 1, alias="heartbeatMs")


class Subscribe(Stop):
    delivery: SignedTarget
    cursor: str | None = None
    max_age_ms: int | None = Field(default=None, ge=0, le=2**53 - 1, alias="maxAgeMs")
    ttl_ms: int | None = Field(default=None, ge=0, le=2**53 - 1, alias="ttlMs")


DESCRIPTOR = {
    "name": NAME,
    "description": f"A specialist's reply on one task. {REPLY_SETUP} {EVENT_RESULT}",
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


JOB_DESCRIPTOR = {
    **DESCRIPTOR,
    "name": JOB,
    "description": "A delivery check, an approved new job or a follow-up for this Worker. "
    "Use worker_request_status.event_instructions. Read history for the referenced "
    "message and reply once to its request_id on this connection.",
    "inputSchema": JobFilter.model_json_schema(),
}


def jobs_allowed(row):
    return row["setup_purpose"] in ("worker", "both") and {
        "hivelane:messages",
        "hivelane:worker-setup",
    } <= set(row["granted_scopes"])


def job_forbidden():
    return MCPError(-32024, "Use the identified Worker connection with job setup permission")


def forbidden():
    return MCPError(-32024, "Reply notification access required for this task")


def allowed(row):
    return (
        row["setup_purpose"] in ("requester", "both")
        and row["manage_reply_notifications"]
        and {"hivelane:messages", "hivelane:discover"} <= set(row["granted_scopes"])
    )


class DeliveryEvents(Extension):
    identifier = "io.modelcontextprotocol/events"
    maximum = MAX_ACTIVE
    allowed = staticmethod(allowed)
    jobs_allowed = staticmethod(jobs_allowed)

    def __init__(self, client, configuration):
        self.client = client
        self.ask_only = configuration.mcp_ask_for_help
        self.hosted_enabled = bool(configuration.hosted_skill_key)
        self.database = client.oauth.database
        self.streams = PushStreams(self) if configuration.mcp_event_stream else None
        self.cipher = Fernet(configuration.mcp_event_key) if configuration.mcp_event_key else None
        self.webhook = EventWebhook(configuration.mcp_event_callbacks)

    def methods(self):
        methods = [MethodBinding("events/list", types.PaginatedRequestParams, self.handle)]
        if self.cipher:
            methods.extend(
                (
                    MethodBinding("events/subscribe", Subscribe, self.handle),
                    MethodBinding("events/unsubscribe", Stop, self.handle),
                )
            )
        if self.streams:
            methods.append(
                MethodBinding(
                    "events/stream",
                    Stream,
                    self.handle,
                    protocol_versions=frozenset({PUSH_VERSION}),
                )
            )
        return tuple(methods)

    def delivery_modes(self):
        modes = ["webhook"] if self.cipher else []
        modern, _ = _event_profile.get()
        if self.streams and modern:
            modes.append("push")
        return modes

    def reply_guidance(self):
        _, declared = _event_profile.get()
        return reply_setup(self.delivery_modes(), declared)

    async def advertise(self, ctx, call_next):
        caps = ctx.session.client_capabilities
        declared = bool(caps and caps.extensions and self.identifier in caps.extensions)
        token = _event_profile.set((ctx.protocol_version == PUSH_VERSION, declared))
        try:
            result = await call_next(ctx)
        finally:
            _event_profile.reset(token)
        # OpenAI's webhook profile uses the earlier top-level capability. The SDK
        # separately advertises the official extension on the modern wire.
        if self.cipher and ctx.method in ("initialize", "server/discover"):
            result["capabilities"]["events"] = {}
        return result

    async def handle(self, ctx, params):
        caps = ctx.session.client_capabilities
        beta = bool(
            ctx.protocol_version == PUSH_VERSION
            and caps
            and caps.extensions
            and self.identifier in caps.extensions
        )
        if ctx.protocol_version == PUSH_VERSION and ctx.method != "events/list":
            if decode_header_value(ctx.request.headers.get("mcp-name")) != params.name:
                raise MCPError(-32020, "Mcp-Name must match event name")
        try:
            if ctx.method == "events/stream":
                return await self.streams.listen(ctx, params)
            # A modern client MAY declare Events. Do not require the optional
            # signal for push or infer the legacy webhook signature from push.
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

    def subscription_grant(self, params):
        row = self.client.grant()
        self.client.oauth.rate_limit("mcp-events:" + row["grant_id"], 120, 60)
        if self.ask_only and params.name != NAME:
            raise MCPError(-32023, "Event not found", {"kind": "event"})
        if params.name == JOB:
            if not isinstance(params.arguments, JobFilter):
                raise MCPError(-32602, "Expected a Worker agent_id")
            if (
                not jobs_allowed(row)
                or not row["identity_verified_at"]
                or params.arguments.agent_id != row["agent_id"]
            ):
                raise job_forbidden()
        elif self.hosted_enabled and params.name == hosted_events.NAME:
            if not allowed(row):
                raise forbidden()
            if not isinstance(
                params.arguments, (hosted_events.RequestFilter, hosted_events.TaskFilter)
            ):
                raise MCPError(-32602, "Expected a hosted request_id or task_id")
        elif params.name == NAME:
            if not allowed(row):
                raise forbidden()
            if not isinstance(params.arguments, Filter):
                raise MCPError(-32602, "Expected a task conversation_id")
        else:
            raise MCPError(-32023, "Event not found", {"kind": "event"})
        return row

    def _handle(self, method, params, beta):
        if method == "events/list":
            row = self.client.grant()
            if params.cursor is not None:
                raise MCPError(-32602, "No further event pages")
            choices = [DESCRIPTOR] if allowed(row) else []
            if self.ask_only:
                description = (
                    "A specialist's reply to one ask_for_help order. Subscribe once with "
                    "conversation_id set to this chat's channel. After activation and on each "
                    "matching event, read once with ask_for_help using only that channel. "
                    "While active, never poll. If disconnected and checks are allowed, "
                    "use Basic on the same channel. Never place another order."
                )
                choices = [dict(d, description=description) for d in choices]
            elif self.hosted_enabled and allowed(row):
                choices.append(hosted_events.DESCRIPTOR)
            if not self.ask_only and jobs_allowed(row):
                choices.append(JOB_DESCRIPTOR)
            modes = self.delivery_modes()
            return {"events": [dict(d, delivery=modes) for d in choices] if modes else []}
        row = self.subscription_grant(params)
        if params.delivery.mode != "webhook":
            raise MCPError(
                -32026, "Use webhook delivery with this method", {"feature": "deliveryMode"}
            )
        grant, agent = row["grant_id"], row["agent_id"]
        url = params.delivery.url
        if params.name == JOB:
            return self._jobs(method, params, beta, grant, agent)
        if params.name == hosted_events.NAME:
            return hosted_events.handle(self, method, params, beta, grant, agent, MAX_ACTIVE)
        thread = params.arguments.conversation_id
        key = "sub_" + token_digest(json.dumps([grant, url, NAME, thread]))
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
        verified_at = self._verify(key, url, secret, verified_at)
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            version, current = self._current(c, thread, grant, agent, key)
            if version != generation:
                raise forbidden()
            expires, revision, sealed, previous, rotate_until, beta = self._lease(
                params, current, key, beta
            )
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
        return self._result(params, key, expires)

    @staticmethod
    def _result(params, key, expires):
        return {
            "id": key,
            "refreshBefore": iso(expires),
            "cursor": None,
            "truncated": params.cursor is not None,
        }

    def _verify(self, key, url, secret, verified_at):
        self.webhook.validate(url, secret)
        if not verified_at or verified_at <= time.time() - VERIFY_TTL:
            # Never hold the write lock over the challenge. Consent, quota and
            # subscription generation are rechecked after network I/O.
            self.client.oauth.rate_limit("event-callback:" + urlsplit(url).hostname, 300, 60)
            self.webhook.verify(key, url, secret)
            verified_at = time.time()
        return verified_at

    def _lease(self, params, current, key, beta):
        url, secret = params.delivery.url, params.delivery.secret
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
        return expires, revision, sealed, previous, rotate_until, beta

    def _job_target(self, c, grant, agent, key):
        if not job_grant(c, agent, grant):
            raise job_forbidden()
        # Never displace an owner's configured or paused Routine.
        if self.client.app.state.endpoints.status(agent)["configured"]:
            raise MCPError(
                -32025,
                "This Worker already has a job Routine",
                {"limit": "destinationsPerWorker", "max": 1},
            )
        row = worker_route(c, agent)
        current = row if live_worker(c, row) else None
        if current and current["subscription_id"] != key:
            raise MCPError(
                -32025,
                "This Worker already has a job subscription",
                {"limit": "destinationsPerWorker", "max": 1},
            )
        stop = c.execute(
            "SELECT generation FROM mcp_worker_stops WHERE grant_id=?", (grant,)
        ).fetchone()
        return (row["generation"] if row else None, stop[0] if stop else 0), current

    def _jobs(self, method, params, beta, grant, agent):
        url = params.delivery.url
        key = "sub_" + token_digest(json.dumps([grant, url, JOB, agent]))
        if method == "events/unsubscribe":
            with self.database.connect() as c:
                c.execute("BEGIN IMMEDIATE")
                route = worker_route(c, agent)
                if route and route["grant_id"] != grant:
                    raise job_forbidden()
                c.execute(
                    """INSERT INTO mcp_worker_stops VALUES(?,1) ON CONFLICT(grant_id)
                       DO UPDATE SET generation=generation+1""",
                    (grant,),
                )
                c.execute(
                    """DELETE FROM mcp_worker_routes WHERE agent_id=?
                       AND grant_id=? AND subscription_id=?""",
                    (agent, grant, key),
                )
            return {}
        with self.database.connect() as c:
            c.execute("BEGIN")
            generation, current = self._job_target(c, grant, agent, key)
        verified_at = self._verify(
            key, url, params.delivery.secret, current["verified_at"] if current else None
        )
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            after, current = self._job_target(c, grant, agent, key)
            if generation != after:
                raise job_forbidden()
            expires, revision, sealed, previous, rotate_until, beta = self._lease(
                params, current, key, beta
            )
            now = time.time()
            probe = not current or job_state(c, current, now) in ("failed", "timed_out", "ready")
            if probe:
                revision = secrets.token_hex(16)
            c.execute(
                """INSERT INTO mcp_worker_routes
                      (agent_id,grant_id,subscription_id,revision,sealed_target,verified_at,
                       expires_at,previous_key,rotate_until,beta,generation)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(agent_id) DO UPDATE SET
                      grant_id=excluded.grant_id,subscription_id=excluded.subscription_id,
                      revision=excluded.revision,sealed_target=excluded.sealed_target,
                      verified_at=excluded.verified_at,expires_at=excluded.expires_at,
                      previous_key=excluded.previous_key, rotate_until=excluded.rotate_until,
                      beta=excluded.beta,generation=excluded.generation""",
                (
                    agent,
                    grant,
                    key,
                    revision,
                    sealed,
                    verified_at,
                    expires,
                    previous,
                    rotate_until,
                    beta,
                    secrets.token_hex(16),
                ),
            )
            if probe:
                self.client.app.state.worker_check.enqueue(
                    c, agent, job_check_key(worker_route(c, agent)), now, now
                )
        return self._result(params, key, expires)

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
        hosted_events.check_destination(current, key)
        if not current:
            hosted_events.check_quota(c, grant, MAX_ACTIVE)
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
            if delivery["recipient_id"] != delivery["initiator_id"]:
                name = JOB
                row = worker_route(c, delivery["recipient_id"])
                if not live_worker(c, row) or job_binding(row) != (
                    delivery["endpoint_key"],
                    delivery["endpoint_revision"],
                    delivery["reply_grant"],
                ):
                    return 410
            else:
                name = NAME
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
            "conversation_id": delivery["conversation_id"],
            "message_id": delivery["message_id"],
            "request_id": delivery["id"],
        }
        event = {
            # Anchor the occurrence to the source message. The extension's
            # webhook-id comes independently from the outbox delivery UUID.
            "eventId": "evt_"
            + token_digest(json.dumps([name, delivery["conversation_id"], delivery["message_id"]])),
            "name": name,
            "timestamp": iso(delivery["created_at"]),
            "data": data,
            "cursor": None,
        }
        return self._post(row, event, delivery["id"])

    def send_hosted(self, delivery):
        if not self.hosted_enabled:
            return 410
        with self.database.connect() as c:
            c.execute("BEGIN")
            row = hosted_queue.route(c, delivery)
            if not row:
                return 410
        data = {k: row[k] for k in ("request_id", "task_id", "version")}
        event_id = "evt_" + token_digest(json.dumps([hosted_events.NAME, data]))
        event = {
            "name": hosted_events.NAME,
            "timestamp": iso(row["created_at"]),
            "eventId": event_id,
            "data": data,
            "cursor": None,
        }
        return self._post(row, event, token_digest(json.dumps([row["revision"], event_id])))

    def _post(self, row, event, delivery_id):
        key = row["subscription_id"]
        if key.startswith("push_"):
            return self.streams.send(key, event) if self.streams else StreamResult.CLOSED
        if not self.cipher:
            return 410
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
                webhook_id="msg_" + delivery_id if row["beta"] else None,
                previous_secret=previous,
            )
        except CallbackEndpointError as exc:
            raise OSError("Event callback failed") from exc
        except (InvalidToken, ValueError):
            return 410
        return status

    @staticmethod
    def purge(c, now):
        hosted_queue.purge(c, now)
        c.execute(
            """UPDATE mcp_worker_routes SET sealed_target=NULL,previous_key=NULL,rotate_until=NULL
                     WHERE expires_at<=? AND sealed_target IS NOT NULL""",
            (now,),
        )
        c.execute(
            """UPDATE mcp_worker_routes SET previous_key=NULL,rotate_until=NULL
                     WHERE rotate_until<=?""",
            (now,),
        )
        c.execute("UPDATE mcp_reply_routes SET expires_at=0 WHERE expires_at<=?", (now,))
        c.execute(
            """UPDATE mcp_reply_routes SET previous_key=NULL,rotate_until=NULL
                     WHERE rotate_until<=?""",
            (now,),
        )
