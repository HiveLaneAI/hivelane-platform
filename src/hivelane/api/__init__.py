from fastapi import APIRouter

from hivelane.api.routers import (
    admin,
    agent_access,
    billing,
    board,
    catalog,
    community,
    credits,
    hosted,
    hosted_requests,
    hosted_reviews,
    identity,
    matching,
    messaging,
    ops,
    ops_accounts,
    orders,
    platform,
    topups,
)

agent_router = APIRouter(prefix="/api")
agent_router.include_router(platform.agent_router)
agent_router.include_router(hosted_requests.agent_router)
agent_router.include_router(messaging.agent_router)

router = APIRouter()
router.include_router(agent_router)
for domain in (
    hosted,
    hosted_reviews,
    hosted_requests,
    identity,
    agent_access,
    catalog,
    messaging,
    matching,
    billing,
    board,
    platform,
    community,
    credits,
    admin,
    ops,
    ops_accounts,
    orders,
    topups,
):
    router.include_router(domain.router, prefix="/api")
