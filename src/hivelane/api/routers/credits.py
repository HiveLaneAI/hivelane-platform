"""Only an instance administrator using an owner session can append a new policy."""

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StrictFloat, StrictInt

from hivelane.api.dependencies import AccountOwner, Credentials
from hivelane.api.routers.admin import require_admin
from hivelane.errors import DomainError
from hivelane.models import Input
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
def history(request: Request):
    with request.app.state.auth.database.connect() as c:
        c.execute("BEGIN")
        return turns.policy(c, admin=True)


@router.put("/admin/credits", dependencies=[Depends(require_admin)])
def update(request: Request, owner: AccountOwner, credentials: Credentials, data: Pricing):
    with request.app.state.auth.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        principal = Auth.authenticate_digest(c, token_digest(credentials.credentials))
        if principal != owner or principal.must_change_password or principal.kind != "owner":
            raise DomainError(403, "Administrator sign-in required")
        require_admin(request, principal)
        return turns.change_policy(c, principal.username, **data.model_dump())
