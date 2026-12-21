import secrets
import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StrictInt

from hivelane.api.dependencies import AccountOwner, Credentials, Offset
from hivelane.api.routers.community import DisplayName
from hivelane.errors import DomainError
from hivelane.models import Input, ShortText, Username
from hivelane.modules.identity.roles import Administrator, is_administrator
from hivelane.security import token_digest

router = APIRouter(prefix="/admin")


class Host(Input):
    hostname: ShortText


class PilotAccount(Input):
    username: Username
    display_name: DisplayName
    access: Literal["member", "indexer"]


class RoleChange(Input):
    operator_id: ShortText
    username: Username
    role: Literal["member", "administrator"]
    role_version: StrictInt = Field(ge=0)


def require_admin(request: Request, owner: AccountOwner, credentials: Credentials):
    admin = Administrator(
        owner, token_digest(credentials.credentials), request.app.state.settings.admin_users
    )
    with request.app.state.auth.database.connect() as c:
        c.execute("BEGIN")
        admin.check(c)
    return admin


Admin = Annotated[Administrator, Depends(require_admin)]


@router.get("/access")
def access(request: Request, owner: AccountOwner):
    with request.app.state.auth.database.connect() as c:
        return {
            "allowed": is_administrator(c, owner.account_id, request.app.state.settings.admin_users)
        }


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


@router.post("/indexers", status_code=204)
def allow_indexer(data: Host, request: Request, admin: Admin):
    request.app.state.operations.set_indexer_access(data.hostname, True, admin)


@router.delete("/indexers/{hostname}", status_code=204)
def remove_indexer(hostname: str, request: Request, admin: Admin):
    request.app.state.operations.set_indexer_access(hostname, False, admin)


@router.get("/accounts")
def accounts(request: Request, admin: Admin, offset: Offset = 0):
    rows = request.app.state.operations.accounts(51, offset, admin)
    return {
        "accounts": rows[:50],
        "operator_id": admin.owner.account_id,
        "next_offset": offset + 50 if len(rows) > 50 else None,
    }


@router.put("/accounts/{account_id}/role")
def change_role(
    account_id: str, data: RoleChange, request: Request, admin: Admin, credentials: Credentials
):
    if credentials.scheme != "session":
        raise DomainError(403, "Use the administrator’s browser session.")
    with request.app.state.auth.database.connect() as c:
        return admin.change(c, account_id, **data.model_dump())


@router.get("/role-changes", dependencies=[Depends(require_admin)])
def role_changes(request: Request, offset: Offset = 0):
    with request.app.state.auth.database.connect() as c:
        rows = c.execute(
            """SELECT r.operator_id,
                      CASE WHEN o.account_id IS NULL THEN 'Closed account'
                           ELSE r.operator_username END AS operator_username,
                      r.account_id,
                      CASE WHEN a.account_id IS NULL THEN 'Closed account'
                           ELSE r.username END AS username,
                      r.role,r.changed_at
               FROM account_role_changes r
               LEFT JOIN account_roles o ON o.account_id=r.operator_id
               LEFT JOIN account_roles a ON a.account_id=r.account_id
               ORDER BY r.id DESC LIMIT 51 OFFSET ?""",
            (offset,),
        ).fetchall()
    return {
        "changes": [dict(r) for r in rows[:50]],
        "next_offset": offset + 50 if len(rows) > 50 else None,
    }


@router.post("/accounts", status_code=201)
def provision(data: PilotAccount, request: Request, admin: Admin):
    if data.username in admin.configured:
        raise DomainError(409, "That User ID is reserved.")
    password = secrets.token_urlsafe(24)
    try:
        result = request.app.state.store.create_account(
            data.username,
            password,
            data.display_name if data.access == "member" else None,
            display_name=data.display_name,
            admin=admin,
        )
    except sqlite3.IntegrityError:
        raise DomainError(409, "That User ID is already taken.") from None
    return {**result, "initial_password": password}
