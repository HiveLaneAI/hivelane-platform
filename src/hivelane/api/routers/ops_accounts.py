"""Private account segmentation for an administrator's own browser session."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field, StrictInt

from hivelane.api.dependencies import AccountOwner, Credentials
from hivelane.api.routers.admin import require_admin
from hivelane.errors import DomainError
from hivelane.models import ClientID, Input
from hivelane.modules.identity.service import Auth
from hivelane.modules.ops import classification
from hivelane.security import token_digest


def require_ops_admin(
    request: Request, response: Response, owner: AccountOwner, credentials: Credentials
):
    require_admin(request, owner)
    if credentials.scheme != "session" or "x-hivelane-actor" in request.headers:
        raise DomainError(403, "Use the administrator's own browser session.")
    if request.headers.get("x-hivelane-account", owner.account_id) != owner.account_id:
        raise DomainError(409, "Administrator changed. Reload before continuing.")
    response.headers["Cache-Control"] = "no-store"
    return owner


router = APIRouter(prefix="/admin/ops", dependencies=[Depends(require_ops_admin)])
Offset = Annotated[int, Query(ge=0, le=2**63 - 1)]


class Change(Input):
    account_id: ClientID
    version: StrictInt = Field(ge=0, le=2**63 - 2)
    segment: classification.Segment


class Batch(Input):
    operator_id: ClientID
    batch_id: ClientID
    reason_code: classification.Reason
    changes: list[Change] = Field(min_length=1, max_length=100)


@router.get("/accounts")
def members(
    request: Request,
    owner: AccountOwner,
    segment: classification.Segment | None = None,
    status: classification.Status = "all",
    offset: Offset = 0,
):
    with request.app.state.auth.database.connect() as c:
        return dict(
            operator_id=owner.account_id, **classification.members(c, segment, status, offset)
        )


@router.get("/accounts/{account_id}/history")
def history(request: Request, account_id: ClientID, offset: Offset = 0):
    with request.app.state.auth.database.connect() as c:
        c.execute("BEGIN")
        return classification.history(c, account_id, offset)


@router.post("/classifications")
def classify(request: Request, owner: AccountOwner, credentials: Credentials, data: Batch):
    if data.operator_id != owner.account_id:
        raise DomainError(409, "Administrator changed. Reload before continuing.")
    with request.app.state.auth.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        current = Auth.authenticate_digest(c, token_digest(credentials.credentials))
        if current != owner or current.must_change_password or current.kind != "owner":
            raise DomainError(403, "Administrator sign-in required.")
        require_admin(request, current)
        return classification.apply(
            c,
            current.account_id,
            data.batch_id,
            data.reason_code,
            [change.model_dump() for change in data.changes],
        )
