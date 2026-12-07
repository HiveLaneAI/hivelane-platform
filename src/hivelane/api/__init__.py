from fastapi import APIRouter

from hivelane.api.routers import (
    admin,
    board,
    catalog,
    community,
    identity,
    matching,
    messaging,
    orders,
    platform,
)

router = APIRouter(prefix="/api")
for domain in (identity, catalog, messaging, matching, board, platform, community, admin, orders):
    router.include_router(domain.router)
