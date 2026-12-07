from fastapi import APIRouter, Request

from hivelane.api.dependencies import Actor
from hivelane.models import (
    Feedback,
    Search,
)

router = APIRouter()


@router.post("/search")
def search(data: Search, request: Request, value: Actor):
    return request.app.state.matching.search(value.agent_id, data.query)


@router.post("/recommendations/{recommendation_id}/feedback")
def feedback(recommendation_id: str, data: Feedback, request: Request, value: Actor):
    return request.app.state.matching.feedback(value.agent_id, recommendation_id, data)
