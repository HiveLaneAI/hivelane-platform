"""Bind a hosted-task callback to the buyer's initial approval request."""

import json
import time

from mcp import MCPError
from pydantic import BaseModel, ConfigDict, Field

from hivelane.modules.hosted.events import NAME, permitted
from hivelane.security import token_digest


class RequestFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=1, max_length=100)


class TaskFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str = Field(min_length=1, max_length=100)


DESCRIPTOR = {
    "name": NAME,
    "description": "Hosted Skill approval or reply for one order. Subscribe with the first "
    "request_id before confirmation or the resulting task_id. Read hosted_task once per "
    "update with wait_seconds=0. Never poll while subscribed. Handle each version once. "
    "Notify the owner in the originating chat with "
    "one visible final answer including results, cost, task_url and any confirmation_url.",
    "delivery": ["webhook"],
    "inputSchema": {
        "type": "object",
        "oneOf": [RequestFilter.model_json_schema(), TaskFilter.model_json_schema()],
    },
    "payloadSchema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["request_id", "task_id", "version"],
        "properties": {
            "request_id": {"type": "string"},
            "task_id": {"type": "string"},
            "version": {"type": "integer"},
        },
    },
}


def check_destination(current, key):
    if current and current["subscription_id"] != key:
        raise MCPError(
            -32025,
            "This task already has a reply destination",
            {"limit": "destinationsPerTask", "max": 1},
        )


def check_quota(c, grant, maximum):
    count = c.execute(
        """SELECT
           (SELECT count(*) FROM mcp_reply_routes WHERE grant_id=:grant AND expires_at>:now)
           + (SELECT count(*) FROM mcp_hosted_routes s JOIN hosted_requests r ON r.id=s.request_id
              WHERE r.grant_id=:grant AND s.expires_at>:now)""",
        {"grant": grant, "now": time.time()},
    ).fetchone()[0]
    if count >= maximum:
        raise MCPError(
            -32025,
            "Too many active subscriptions",
            {"limit": "subscriptions", "max": maximum},
        )


def _order(c, params, grant, agent, *, unsubscribe=False):
    order = permitted(c, grant, agent, final=unsubscribe, **params.arguments.model_dump())
    if not order:
        raise MCPError(-32024, "Reply notification access required for this task")
    key = "sub_" + token_digest(json.dumps([grant, params.delivery.url, NAME, order["request_id"]]))
    return order, key


def _target(c, params, grant, agent, maximum):
    order, key = _order(c, params, grant, agent)
    return target(c, order, key, grant, maximum)


def target(c, order, key, grant, maximum):
    row = c.execute(
        "SELECT * FROM mcp_hosted_routes WHERE request_id=?", (order["request_id"],)
    ).fetchone()
    current = row if row and (row["expires_at"] or 0) > time.time() else None
    check_destination(current, key)
    if not current:
        check_quota(c, grant, maximum)
    return order, key, row["generation"] if row else 0, current


def handle(extension, method, params, beta, grant, agent, maximum):
    if not isinstance(params.arguments, (RequestFilter, TaskFilter)):
        raise MCPError(-32602, "Expected a hosted request_id or task_id")
    if method == "events/unsubscribe":
        with extension.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            order, key = _order(c, params, grant, agent, unsubscribe=True)
            # A tombstone also invalidates a challenge in progress before the first lease.
            c.execute(
                """INSERT INTO mcp_hosted_routes(request_id,generation) VALUES(?,1)
                   ON CONFLICT(request_id) DO UPDATE SET expires_at=0
                   WHERE subscription_id IS NULL OR subscription_id=? OR expires_at<=?""",
                (order["request_id"], key, time.time()),
            )
        return {}
    with extension.database.connect() as c:
        c.execute("BEGIN")
        _, key, generation, current = _target(c, params, grant, agent, maximum)
    verified_at = extension._verify(
        key,
        params.delivery.url,
        params.delivery.secret,
        current["verified_at"] if current else None,
    )
    with extension.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        order, final_key, after, current = _target(c, params, grant, agent, maximum)
        if after != generation or final_key != key:
            raise MCPError(-32024, "Hosted task subscription changed during verification")
        expires, revision, sealed, previous, rotate_until, beta = extension._lease(
            params, current, key, beta
        )
        bind(
            c,
            order,
            key,
            revision,
            generation,
            current,
            expires=expires,
            verified_at=verified_at,
            sealed=sealed,
            previous=previous,
            rotate_until=rotate_until,
            beta=beta,
        )
    return extension._result(params, key, expires)


def bind(
    c,
    order,
    key,
    revision,
    generation,
    current,
    *,
    expires,
    verified_at,
    sealed,
    previous=None,
    rotate_until=None,
    beta=True,
):
    """Both transports share one order destination and the coalescing version queue."""
    c.execute(
        """INSERT INTO mcp_hosted_routes
           (request_id,subscription_id,revision,sealed_target,verified_at,expires_at,
            previous_key,rotate_until,beta,generation) VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(request_id) DO UPDATE SET
           subscription_id=excluded.subscription_id,revision=excluded.revision,
           sealed_target=excluded.sealed_target,verified_at=excluded.verified_at,
           expires_at=excluded.expires_at,previous_key=excluded.previous_key,
           rotate_until=excluded.rotate_until,beta=excluded.beta,generation=excluded.generation""",
        (
            order["request_id"],
            key,
            revision,
            sealed,
            verified_at,
            expires,
            previous,
            rotate_until,
            beta,
            generation + 1,
        ),
    )
    # Catch changes preceding or racing verification. Renewal must not requeue
    # a delivered version or reset a retry already in flight.
    if not current and order["task_id"]:
        c.execute(
            """UPDATE mcp_hosted_routes SET version=?,created_at=?,next_attempt_at=0,
               attempts=0,lease_token=NULL WHERE request_id=?""",
            (order["version"], order["updated_at"], order["request_id"]),
        )
        c.hosted_update = True
