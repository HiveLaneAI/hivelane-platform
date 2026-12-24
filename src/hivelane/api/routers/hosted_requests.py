"""Task-scoped buyer operations and separate browser-only owner decisions."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field

from hivelane.api.dependencies import Actor
from hivelane.api.routers.hosted import Writer
from hivelane.errors import DomainError
from hivelane.models import ClientID, Input, Review
from hivelane.modules.hosted import requests
from hivelane.modules.hosted.commands import Brief, Finish, Message
from hivelane.modules.hosted.service import OwnerSession


def no_cache(response: Response):
    response.headers["Cache-Control"] = "no-store"


def browser(request: Request, owner: Writer):
    if not getattr(request.state, "owner_session", False):
        raise DomainError(403, "Sign in with your browser to review this request.")
    return owner


def connection(request: Request, actor: Actor):
    grant = getattr(request.state, "requester_grant", None)
    if not grant or not grant.can_dispatch:
        raise DomainError(403, "A requester connection is required.")
    return requests.Buyer(actor.account_id, actor.agent_id, grant.id)


Owner = Annotated[OwnerSession, Depends(browser)]
Buyer = Annotated[requests.Buyer, Depends(connection)]
router = APIRouter(prefix="/v1/hosted", dependencies=[Depends(no_cache)])
agent_router = APIRouter(prefix="/v1/hosted/buyer", dependencies=[Depends(no_cache)])


class Feedback(Review):
    client_key: ClientID


class Removal(Input):
    client_key: ClientID


class Budget(Input):
    limit: int = Field(strict=True, ge=1, le=999)
    automatic: bool = Field(strict=True)
    version: int = Field(strict=True, ge=0)


class FollowUp(Message):
    use_budget: bool = Field(default=False, strict=True)


@router.put("/tasks/{identifier}/budget")
def update_budget(request: Request, owner: Owner, identifier: str, data: Budget):
    return requests.update_budget(request.app.state.hosted, owner, identifier, data)


class Decision(Input):
    budget: Budget | None = None
    action: Literal["approve", "reject"]


@router.get("/requests/{identifier}")
def preview(request: Request, owner: Owner, identifier: str):
    return requests.preview(request.app.state.hosted, owner, identifier, owner_view=True)


@router.post("/requests/{identifier}")
def decide(request: Request, owner: Owner, identifier: str, data: Decision):
    return requests.decide(request.app.state.hosted, owner, identifier, data.action, data.budget)


@agent_router.post("/requests")
def prepare(request: Request, buyer: Buyer, data: Brief):
    return requests.prepare(request.app.state.hosted, buyer, None, data)


@agent_router.get("/requests/{identifier}")
def status(request: Request, buyer: Buyer, identifier: str):
    return requests.status(request.app.state.hosted, buyer, identifier)


@agent_router.get("/tasks/{job}")
def detail(request: Request, buyer: Buyer, job: str):
    return requests.detail(request.app.state.hosted, buyer, job)


@agent_router.post("/tasks/{job}/messages")
def message(request: Request, buyer: Buyer, job: str, data: FollowUp):
    message = Message.model_validate(data.model_dump(exclude={"use_budget"}))
    return requests.prepare(
        request.app.state.hosted, buyer, job, message, use_budget=data.use_budget
    )


@agent_router.post("/tasks/{job}/actions")
def finish(request: Request, buyer: Buyer, job: str, data: Finish):
    return requests.finish(request.app.state.hosted, buyer, job, data)


@agent_router.put("/tasks/{job}/review")
def review(request: Request, buyer: Buyer, job: str, data: Feedback):
    return requests.review(request.app.state.hosted, buyer, job, data.client_key, data)


@agent_router.delete("/tasks/{job}/review")
def withdraw(request: Request, buyer: Buyer, job: str, data: Removal):
    return requests.review(request.app.state.hosted, buyer, job, data.client_key, None)
