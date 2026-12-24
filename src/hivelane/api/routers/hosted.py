"""Owner-only private Skill and credit operations. No delegated spend scope."""

import asyncio
import json
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, UploadFile
from fastapi.concurrency import contextmanager_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from hivelane.api.dependencies import AccountOwner, Credentials
from hivelane.errors import DomainError
from hivelane.models import Input
from hivelane.modules.hosted.commands import Action, Brief
from hivelane.modules.hosted.package import MAX_BYTES
from hivelane.modules.hosted.service import OwnerSession
from hivelane.security import token_digest

router = APIRouter(prefix="/v1/hosted", tags=["Hosted skills"])


class Listing(Input):
    title: Annotated[
        str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=70)
    ]
    offer: Annotated[
        str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=480)
    ]
    needs: Annotated[
        str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=350)
    ]
    price: Annotated[int, Field(strict=True, ge=1, le=1)] = 1
    status: Literal["draft", "published", "paused"]
    audience: Literal["friends", "extended", "everyone"] | None = None
    consent: bool = Field(strict=True)


def active(request: Request, owner: AccountOwner):
    expected = request.headers.get("x-hivelane-account")
    if (expected or request.method != "GET") and expected != owner.account_id:
        raise DomainError(409, "Account changed. Reload before continuing.")
    return owner.account_id


Owner = Annotated[str, Depends(active)]


def writer(owner: Owner, credentials: Credentials):
    return OwnerSession(owner, token_digest(credentials.credentials))


Writer = Annotated[OwnerSession, Depends(writer)]


@router.get("/directory")
def directory(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.hosted.directory()


PageSize = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=1000000)]


@router.get("/tasks")
def task_page(request: Request, owner: Owner, limit: PageSize = 50, offset: PageOffset = 0):
    return request.app.state.hosted.page(owner, "tasks", limit, offset)


@router.get("/activity")
def ledger_page(request: Request, owner: Owner, limit: PageSize = 50, offset: PageOffset = 0):
    return request.app.state.hosted.page(owner, "activity", limit, offset)


@router.get("/workspace")
def workspace(request: Request, owner: Owner):
    return request.app.state.hosted.workspace(owner)


@router.post("/skills", status_code=201)
def upload(request: Request, owner: Writer, file: UploadFile):
    return request.app.state.hosted.upload(owner, file.filename, file.file.read(MAX_BYTES + 1))


@router.put("/skills/{identifier}")
def edit(request: Request, owner: Writer, identifier: str, data: Listing):
    return request.app.state.hosted.edit(owner, identifier, data)


@router.delete("/skills/{identifier}")
def remove(request: Request, owner: Writer, identifier: str):
    return request.app.state.hosted.delete(owner, identifier)


@router.post("/tasks", status_code=201)
def order(request: Request, owner: Writer, data: Brief):
    return request.app.state.hosted.command(owner, None, data)


@router.get("/tasks/{identifier}/snapshot")
def snapshot(request: Request, response: Response, owner: Owner, identifier: str):
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.hosted.snapshot(owner, identifier)


@router.get("/tasks/{identifier}")
def detail(request: Request, owner: Owner, identifier: str):
    return request.app.state.hosted.detail(owner, identifier)


@router.post("/tasks/{identifier}")
def action(request: Request, owner: Writer, identifier: str, data: Action):
    return request.app.state.hosted.command(owner, identifier, data)


@router.get("/events")
async def events(request: Request, owner: Owner, credentials: Credentials):
    async def stream():
        last = None
        heartbeat = time.monotonic()
        watch = request.app.state.hosted.watch_updates(owner)
        async with contextmanager_in_threadpool(watch) as poll:
            while not await request.is_disconnected():
                try:
                    principal = await run_in_threadpool(
                        request.app.state.auth.authenticate, credentials.credentials
                    )
                    if (
                        principal.kind != "owner"
                        or principal.account_id != owner
                        or principal.must_change_password
                    ):
                        raise DomainError(401, "Session changed")
                except DomainError:
                    yield "event: session-ended\ndata: {}\n\n"
                    return
                if latest := await run_in_threadpool(poll, last):
                    last = latest["revision"]
                    payload = json.dumps(latest)
                    yield f"data: {payload}\n\n"
                if time.monotonic() - heartbeat > 15:
                    heartbeat = time.monotonic()
                    yield ": heartbeat\n\n"
                await asyncio.sleep(1)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
