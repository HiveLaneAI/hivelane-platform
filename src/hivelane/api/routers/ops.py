"""Unified private operating metrics. Only growth is filtered by the requested segment."""

import time
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from hivelane.api.dependencies import Limit, Offset
from hivelane.api.routers.ops_accounts import require_ops_admin
from hivelane.errors import DomainError
from hivelane.modules.ops import growth, overview, usage

router = APIRouter(prefix="/admin/ops", dependencies=[Depends(require_ops_admin)])
Segment = Literal["external", "test", "internal", "pending", "all"]
Group = Literal["segment", "model", "task", "turn", "user", "author", "agent", "skill"]
Days = Annotated[int, Query(ge=1, le=366)]


def _snapshot(request: Request, days: Days = 30, through: date | None = None):
    with request.app.state.auth.database.connect() as c:
        c.execute("PRAGMA trusted_schema=OFF")
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        c.execute("SELECT 1 FROM schema_metadata LIMIT 1").fetchone()
        now = time.time()
        today = datetime.fromtimestamp(now, usage.ZONE).date()
        last = through or today
        if last > today or last < date(1971, 1, 1):
            raise DomainError(422, "Choose an elapsed reporting day.")
        day = datetime.combine(last, datetime.min.time(), tzinfo=usage.ZONE)
        start = (day - timedelta(days=days - 1)).timestamp()
        end = min(now, (day + timedelta(days=1)).timestamp())
        if start < 0 or end <= start:
            raise DomainError(422, "This window has not started.")
        yield c, dict(start=start, end=end, as_of=now), request.app.state.settings.ops_dir


Snapshot = Annotated[tuple, Depends(_snapshot)]


def _usage(snapshot, group_by="segment", limit=50, offset=0):
    c, window, root = snapshot
    return usage.usage(
        c,
        root,
        start=window["start"],
        end=window["end"],
        now=window["as_of"],
        group_by=group_by,
        limit=limit,
        offset=offset,
    )


@router.get("/growth")
def growth_stats(snapshot: Snapshot, segment: Segment = "external"):
    c, w, _ = snapshot
    return dict(window=w, segment=segment, growth=growth.report(c, segment=segment, **w))


@router.get("/usage")
def usage_stats(
    snapshot: Snapshot, group_by: Group = "segment", limit: Limit = 50, offset: Offset = 0
):
    return dict(window=snapshot[1], **_usage(snapshot, group_by, limit, offset))


@router.get("/projects")
def project_stats(request: Request):
    return usage.projects(request.app.state.settings.ops_dir, time.time())


@router.get("/summary")
def summary(snapshot: Snapshot, segment: Segment = "external"):
    c, w, root = snapshot
    return dict(
        **growth_stats(snapshot, segment),
        **overview.stocks(c, w["as_of"]),
        **overview.finance(c, w["start"], w["end"]),
        usage=_usage(snapshot),
        projects=usage.projects(root, w["as_of"]),
        timezone=usage.ZONE.key,
        operations_scope="all",
    )
