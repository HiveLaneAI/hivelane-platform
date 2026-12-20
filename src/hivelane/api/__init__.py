from fastapi import APIRouter

from hivelane.api.routers import (
    admin,
    agent_access,
    board,
    catalog,
    community,
    credits,
    hosted,
    identity,
    matching,
    messaging,
    orders,
    platform,
)

agent_router = APIRouter(prefix="/api")
agent_router.include_router(platform.agent_router)
agent_router.include_router(messaging.agent_router)

router = APIRouter()
router.include_router(agent_router)
for domain in (
    hosted,
    identity,
    agent_access,
    catalog,
    messaging,
    matching,
    board,
    platform,
    community,
    credits,
    admin,
    orders,
):
    router.include_router(domain.router, prefix="/api")
