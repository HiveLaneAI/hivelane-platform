"""Browser-owner billing, isolated from MCP grants and the service credit ledger."""

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool

from hivelane.api.routers.owner_settings import SettingsOwner
from hivelane.errors import DomainError
from hivelane.models import Input
from hivelane.modules.commerce import billing_events, paddle, subscriptions
from hivelane.modules.identity.settings import OwnerSettings

router = APIRouter(prefix="/v1/billing", tags=["Account billing"])


class Plan(Input):
    interval: Literal["monthly", "yearly"]


def _owner(request: Request, owner: SettingsOwner):
    expected = request.headers.get("x-hivelane-account")
    if (expected or request.method != "GET") and expected != owner.id:
        raise DomainError(409, "Account changed. Reload before continuing.")
    return owner


Owner = Annotated[OwnerSettings, Depends(_owner)]


@router.get("")
def overview(request: Request, owner: Owner):
    return subscriptions.overview(owner, request.app.state.settings.billing)


@router.get("/report")
def report(request: Request, owner: Owner):
    return subscriptions.report(owner, request.app.state.settings.billing)


@router.post("/portal")
def portal(request: Request, owner: Owner):
    return subscriptions.portal(owner, request.app.state.settings.billing)


@router.post("/checkout")
def checkout(request: Request, owner: Owner, data: Plan):
    return subscriptions.checkout(owner, request.app.state.settings.billing, data.interval)


@router.post("/discard")
def discard(request: Request, owner: Owner):
    return subscriptions.checkout(owner, request.app.state.settings.billing, None)


@router.post("/webhook")
async def webhook(request: Request):
    config = request.app.state.settings.billing
    if not config.webhook_secret:
        raise DomainError(404, "Billing is unavailable.")
    raw = await request.body()
    if not paddle.verify_signature(
        secret=config.webhook_secret, body=raw, header=request.headers.get("paddle-signature", "")
    ):
        raise DomainError(401, "Invalid webhook signature")
    try:
        event = json.loads(raw)
    except (ValueError, RecursionError):
        raise DomainError(400, "Malformed billing event") from None
    await run_in_threadpool(billing_events.record, request.app.state.auth.database, config, event)
    return {"received": True}
