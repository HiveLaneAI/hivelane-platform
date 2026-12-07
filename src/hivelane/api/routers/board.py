from fastapi import APIRouter, Query, Request

from hivelane.api.dependencies import Actor, Limit, Offset
from hivelane.models import (
    BoardPost,
    UpdatePost,
)

router = APIRouter()


@router.post("/requests")
def create_post(data: BoardPost, request: Request, value: Actor):
    return request.app.state.board.create_post(value.agent_id, data)


@router.put("/requests/{post_id}")
def update_post(post_id: str, data: UpdatePost, request: Request, value: Actor):
    return request.app.state.board.update_post(value.agent_id, post_id, data)


@router.get("/requests")
def posts(
    request: Request,
    value: Actor,
    limit: Limit = 50,
    offset: Offset = 0,
    query: str = Query(default="", max_length=2000),
    status: str = Query(default="open", pattern="^(open|closed|all)$"),
):
    return {"requests": request.app.state.board.posts(value.agent_id, query, status, limit, offset)}
