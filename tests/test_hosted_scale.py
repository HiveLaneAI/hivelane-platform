"""A single open task must not reload the rest of an account's history."""

import json

from test_hosted import ROOT, order, publish, workspace
from test_hosted import market as market


def test_private_pages_have_deterministic_order_and_constant_queries(market, monkeypatch):
    seller, buyer, *_ = market
    job = order(buyer, publish(seller)).json()["id"]
    service = buyer.app.state.hosted
    owner = workspace(buyer)["account_id"]
    db = service.database
    original = db.connect
    from contextlib import contextmanager

    trace = []

    @contextmanager
    def track():
        with original() as c:
            c.set_trace_callback(trace.append)
            yield c

    monkeypatch.setattr(db, "connect", track)
    sizes = []
    previous = 1
    for n in [1, 100, 1000]:
        with original() as c:
            c.executemany(
                """INSERT INTO hosted_tasks(id,service_id,buyer,seller,title,price,
                     created_at,updated_at,status)
                   SELECT ?,service_id,buyer,seller,title,price,created_at,updated_at,'cancelled'
                   FROM hosted_tasks WHERE id=?""",
                [(str(i), job) for i in range(previous, n)],
            )
        previous = n
        trace.clear()
        full = service.workspace(owner)
        queries = len(trace)
        assert len(full["tasks"]) == n
        small = service.snapshot(owner, job)
        assert small["task"]["billing"] == next(
            t["billing"] for t in full["tasks"] if t["id"] == job
        )
        assert small["wallet"]["available"] == full["wallet"]["available"]
        sizes.append((queries, len(json.dumps(small)), len(json.dumps(full))))
    print("sql, snapshot bytes, workspace bytes", sizes)
    assert max(m[0] for m in sizes) - min(m[0] for m in sizes) <= 1
    assert len({m[1] for m in sizes}) == 1
    for offset in (0, 50, 999):
        page = buyer.get(ROOT + f"/tasks?limit=50&offset={offset}").json()
        assert page["tasks"] == full["tasks"][offset : offset + 50]
        assert page["next_offset"] == (offset + 50 if offset < 950 else None)
    assert buyer.get(ROOT + "/tasks?limit=101").status_code == 422
    activity = buyer.get(ROOT + "/activity?limit=1").json()
    assert activity["activity"] == full["wallet"]["activity"][:1]
    assert activity["next_offset"] == 1
    assert seller.get(ROOT + "/tasks?limit=1").json()["tasks"][0]["side"] == "sell"
