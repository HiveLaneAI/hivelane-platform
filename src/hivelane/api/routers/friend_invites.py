"""Only an owner can view the invitation card and act on it."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from hivelane.api.dependencies import AccountOwner, Credentials, SignedIn
from hivelane.errors import DomainError
from hivelane.models import ClientID, Input
from hivelane.modules.identity.invite_handoff import agent_handoff, limit_preview
from hivelane.modules.identity.invites import Invites
from hivelane.security import token_digest


def enabled(request: Request):
    if not request.app.state.settings.friend_invites_enabled:
        raise DomainError(404, "Invitations unavailable.")


router = APIRouter(prefix="/friend-invites", dependencies=[Depends(enabled)])


class Issue(Input):
    request_id: ClientID
    replace_id: ClientID | None = None


class InviteCode(Input):
    code: str = Field(min_length=1, max_length=512, repr=False)


class Preview(InviteCode):
    invite_ref: str | None = Field(default=None, max_length=32, repr=False)


class Confirm(InviteCode):
    confirmation: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)


class Share(Input):
    method: Literal["link", "code", "agent", "native"]


def peer(request):
    return request.client.host if request.client else "unknown"


def owner_service(request: Request, owner: AccountOwner, credentials: Credentials):
    if "x-hivelane-actor" in request.headers:
        raise DomainError(403, "Use the account owner session.")
    expected = request.headers.get("x-hivelane-account")
    if (credentials.scheme == "session" or expected is not None) and expected != owner.account_id:
        raise DomainError(409, "Account changed. Please reopen the invitation.")
    state = request.app.state
    return Invites(
        state.auth.database,
        state.settings,
        owner,
        token_digest(credentials.credentials),
        peer(request),
    )


Service = Annotated[Invites, Depends(owner_service)]


@router.get("/current")
def current(service: Service):
    return service.current()


@router.post("")
def create(service: Service, data: Issue):
    return service.create(data.request_id, data.replace_id)


@router.delete("/{identifier}", status_code=204)
def revoke(identifier: str, service: Service):
    service.revoke(identifier)


@router.post("/{identifier}/share", status_code=204)
def track_share(identifier: str, service: Service, data: Share):
    service.share(identifier, data.method)


@router.post("/preview")
def preview(request: Request, viewer: SignedIn, credentials: Credentials, data: Preview):
    state = request.app.state
    limit_preview(state.auth.database, viewer.account_id, peer(request))
    if viewer.kind != "owner" or "x-hivelane-actor" in request.headers:
        return agent_handoff(
            state.auth.database,
            state.settings.site_origin or state.settings.mcp_public_url,
            data.code,
            data.invite_ref,
        )
    return owner_service(request, viewer, credentials).resolve(data.code)


@router.post("/request")
def send(service: Service, data: Confirm):
    return service.resolve(data.code, data.confirmation)
