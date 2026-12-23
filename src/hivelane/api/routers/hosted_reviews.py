"""Public Skill feedback and verified account-owner reviews."""

from fastapi import APIRouter, Request, Response

from hivelane.api.dependencies import Limit, Offset
from hivelane.api.routers.hosted import Writer
from hivelane.models import Review, ReviewSort
from hivelane.modules.hosted import reviews

router = APIRouter(prefix="/v1/hosted", tags=["Hosted skills"])


@router.get("/directory/{skill_id}/reviews")
def public_reviews(
    request: Request,
    response: Response,
    skill_id: str,
    limit: Limit = 20,
    offset: Offset = 0,
    sort: ReviewSort = "newest",
):
    response.headers["Cache-Control"] = "no-store"
    return reviews.read(request.app.state.hosted, skill_id, limit, offset, sort)


@router.get("/skills/{skill_id}/reviews")
def account_reviews(
    request: Request,
    response: Response,
    owner: Writer,
    skill_id: str,
    limit: Limit = 20,
    offset: Offset = 0,
    sort: ReviewSort = "newest",
):
    response.headers["Cache-Control"] = "no-store"
    return reviews.read(request.app.state.hosted, skill_id, limit, offset, sort, owner)


@router.put("/skills/{skill_id}/review")
def review_skill(request: Request, owner: Writer, skill_id: str, data: Review):
    return reviews.change(request.app.state.hosted, owner, skill_id, data)


@router.delete("/skills/{skill_id}/review")
def remove_review(request: Request, owner: Writer, skill_id: str):
    return reviews.change(request.app.state.hosted, owner, skill_id, None)
