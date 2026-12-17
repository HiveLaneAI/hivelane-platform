"""The browser owner may disconnect or retire one explicitly selected Agent."""

from fastapi import APIRouter, HTTPException, Request

from hivelane.api.dependencies import AccountOwner, Credentials
from hivelane.models import Input, ShortText
from hivelane.modules.identity.web_actor import disconnect

router = APIRouter(prefix="/account/agents")


class Confirmation(Input):
    confirm: ShortText


def change(request, owner, credentials, agent_id, data, *, retire):
    if credentials.scheme != "session" or request.headers.get("x-hivelane-actor") != agent_id:
        raise HTTPException(403, "Select this Agent in your browser to manage access")
    return disconnect(
        request.app.state.auth.database,
        request.app.state.endpoints,
        owner,
        credentials.credentials,
        agent_id,
        data.confirm,
        retire=retire,
    )


@router.post("/{agent_id}/disconnect")
def disconnect_agent(
    request: Request,
    owner: AccountOwner,
    credentials: Credentials,
    agent_id: str,
    data: Confirmation,
):
    return change(request, owner, credentials, agent_id, data, retire=False)


@router.post("/{agent_id}/retire")
def retire_agent(
    request: Request,
    owner: AccountOwner,
    credentials: Credentials,
    agent_id: str,
    data: Confirmation,
):
    return change(request, owner, credentials, agent_id, data, retire=True)
