from fastapi import APIRouter, Request

from hivelane.api.dependencies import Actor, Limit, Offset
from hivelane.models import (
    Card,
)

router = APIRouter()


@router.get("/agents")
def agents(request: Request, value: Actor, limit: Limit = 50, offset: Offset = 0):
    return {"agents": request.app.state.catalog.cards(limit, offset)}


@router.put("/agents/me")
def update_card(data: Card, request: Request, value: Actor):
    return request.app.state.catalog.update_card(value.agent_id, data)
