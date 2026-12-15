import secrets
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Request

from hivelane.api.dependencies import AccountOwner, Offset
from hivelane.api.routers.community import DisplayName
from hivelane.errors import DomainError
from hivelane.models import Input, ShortText, Username

router = APIRouter(prefix="/admin")


class Host(Input):
    hostname: ShortText


class PilotAccount(Input):
    username: Username
    display_name: DisplayName
    access: Literal["member", "indexer"]


def administrator(request: Request, owner: AccountOwner):
    return owner.username in request.app.state.settings.admin_users


def require_admin(request: Request, owner: AccountOwner):
    if not administrator(request, owner):
        raise DomainError(403, "This action requires a Hivelane administrator.")


@router.get("/access")
def access(request: Request, owner: AccountOwner):
    return {"allowed": administrator(request, owner)}


@router.get("/deliveries/summary", dependencies=[Depends(require_admin)])
def delivery_summary(request: Request):
    return {"groups": request.app.state.operations.delivery_summary()}


@router.get("/deliveries", dependencies=[Depends(require_admin)])
def delivery(request: Request, event_id: ShortText | None = None):
    return request.app.state.operations.delivery(event_id)


@router.get("/indexers", dependencies=[Depends(require_admin)])
def indexers(request: Request):
    return {
        "allowed_hosts": request.app.state.operations.indexer_hosts(
            request.app.state.settings.indexer_hosts
        )
    }


@router.post("/indexers", status_code=204, dependencies=[Depends(require_admin)])
def allow_indexer(data: Host, request: Request):
    request.app.state.operations.set_indexer_access(data.hostname, True)


@router.delete("/indexers/{hostname}", status_code=204, dependencies=[Depends(require_admin)])
def remove_indexer(hostname: str, request: Request):
    request.app.state.operations.set_indexer_access(hostname, False)


@router.get("/accounts", dependencies=[Depends(require_admin)])
def accounts(request: Request, offset: Offset = 0):
    rows = request.app.state.operations.accounts(51, offset)
    return {"accounts": rows[:50], "next_offset": offset + 50 if len(rows) > 50 else None}


@router.post("/accounts", status_code=201, dependencies=[Depends(require_admin)])
def provision(data: PilotAccount, request: Request):
    password = secrets.token_urlsafe(24)
    try:
        result = request.app.state.store.create_account(
            data.username,
            password,
            data.display_name if data.access == "member" else None,
            display_name=data.display_name,
        )
    except sqlite3.IntegrityError:
        raise DomainError(409, "That User ID is already taken.") from None
    return {**result, "initial_password": password}
