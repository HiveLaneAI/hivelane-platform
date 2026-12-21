"""Only an instance administrator using an owner session can append a new policy."""

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StrictFloat, StrictInt

from hivelane.api.dependencies import AccountOwner, Credentials
from hivelane.api.routers.admin import require_admin
from hivelane.errors import DomainError
from hivelane.models import Input, Username
from hivelane.modules.commerce import turns
from hivelane.modules.identity.service import Auth
from hivelane.security import token_digest

router = APIRouter(tags=["Credit policies"])


class Pricing(Input):
    version: StrictInt = Field(ge=1)
    signup_credits: StrictInt = Field(ge=0, le=10000)
    skill_reward: StrictFloat = Field(ge=0, le=1, allow_inf_nan=False)
    agent_reward: StrictFloat = Field(ge=0, le=1, allow_inf_nan=False)


@router.get("/v1/credits/policy")
def current(request: Request):
    with request.app.state.auth.database.connect() as c:
        return turns.policy(c)


@router.get("/admin/credits", dependencies=[Depends(require_admin)])
def history(request: Request, owner: AccountOwner):
    with request.app.state.auth.database.connect() as c:
        c.execute("BEGIN")
        return dict(
            **turns.policy(c, admin=True), operator_id=owner.account_id, deposits=turns.deposits(c)
        )


@router.put("/admin/credits", dependencies=[Depends(require_admin)])
def update(request: Request, owner: AccountOwner, credentials: Credentials, data: Pricing):
    with request.app.state.auth.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        principal = Auth.authenticate_digest(c, token_digest(credentials.credentials))
        if principal != owner or principal.must_change_password or principal.kind != "owner":
            raise DomainError(403, "Administrator sign-in required")
        require_admin(request, principal)
        return turns.change_policy(c, principal.username, **data.model_dump())


class Deposit(Input):
    username: Username
    operator_id: str = Field(min_length=1, max_length=128)
    credits: StrictInt = Field(ge=1, le=10000)
    reference: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{5,63}$")


@router.post("/admin/credits/deposits", dependencies=[Depends(require_admin)])
def preload(request: Request, owner: AccountOwner, credentials: Credentials, data: Deposit):
    if credentials.scheme != "session":
        raise DomainError(403, "Use the administrator’s browser session.")
    if owner.account_id != data.operator_id:
        raise DomainError(409, "Administrator changed. Reload before continuing.")
    with request.app.state.auth.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        current = Auth.authenticate_digest(c, token_digest(credentials.credentials))
        if current != owner or current.must_change_password or current.kind != "owner":
            raise DomainError(403, "Administrator sign-in required")
        require_admin(request, current)
        return turns.deposit(c, **data.model_dump())
