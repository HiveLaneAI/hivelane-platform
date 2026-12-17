"""Resumable, authorized inbox change notifications over Server-Sent Events."""

import asyncio
import json
import time

from starlette.concurrency import run_in_threadpool

from hivelane.errors import DomainError
from hivelane.modules.identity.web_actor import web_actor


def event(kind, data, cursor=None):
    identifier = f"id: {cursor}\n" if cursor is not None else ""
    return identifier + f"event: {kind}\ndata: {json.dumps(data)}\n\n"


async def inbox_events(request, principal, token, after, poll_seconds=1, heartbeat_seconds=15):
    messaging = request.app.state.messaging
    auth = request.app.state.auth
    latest = await run_in_threadpool(
        messaging.latest_message_id, principal.agent_id, principal.kind == "owner"
    )
    cursor = latest if after is None else min(after, latest)
    yield "retry: 2000\n" + event(
        "ready", {"agent_id": principal.agent_id, "cursor": cursor}, cursor
    )
    heartbeat = time.monotonic()
    while not await request.is_disconnected():
        try:
            current = await run_in_threadpool(auth.authenticate, token)
            if actor := getattr(request, "headers", {}).get("x-hivelane-actor"):
                current = await run_in_threadpool(web_actor, auth.database, current, actor)
            if current != principal or current.must_change_password:
                raise DomainError(401, "Session changed")
        except DomainError:
            yield event("session-ended", {})
            return
        rows = await run_in_threadpool(
            messaging.updates, principal.agent_id, cursor, owner_review=principal.kind == "owner"
        )
        if rows:
            cursor = rows[-1]["id"]
            yield event(
                "messages",
                {"conversation_ids": sorted({row["conversation_id"] for row in rows})},
                cursor,
            )
        if time.monotonic() - heartbeat >= heartbeat_seconds:
            yield event("heartbeat", {})
            heartbeat = time.monotonic()
        await asyncio.sleep(0 if len(rows) == 100 else poll_seconds)
