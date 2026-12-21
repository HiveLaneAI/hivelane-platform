"""The browser supplies an opaque retry key and a pack choice, never the quoted terms."""

from typing import Literal

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import Field

from hivelane.api.routers.billing import Owner
from hivelane.errors import DomainError
from hivelane.models import Input
from hivelane.modules.commerce import creem, topups

router = APIRouter(prefix="/v1/credits/top-ups", tags=["Credit top-ups"])


class Checkout(Input):
    pack_id: Literal["starter", "standard", "plus"]
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,100}$")


@router.get("")
def overview(request: Request, owner: Owner):
    return topups.overview(request.app.state.settings.creem)


@router.post("/checkout")
def checkout(request: Request, owner: Owner, data: Checkout):
    return topups.checkout(owner, request.app.state.settings, **data.model_dump())


@router.post("/webhook")
async def webhook(request: Request):
    config = request.app.state.settings.creem
    if not config.test_enabled:
        raise DomainError(404, "Credit checkout is unavailable.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > creem.MAX_BYTES:
            raise DomainError(413, "Webhook payload too large.")
        raw.extend(chunk)
    event = creem.verified_event(
        bytes(raw), request.headers.getlist("creem-signature"), config.webhook_secret
    )
    if event is not None:
        await run_in_threadpool(topups.record, request.app.state.auth.database, event)
    return {"received": True}
