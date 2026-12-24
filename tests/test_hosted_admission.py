"""Only an explicit busy response can postpone the current turn."""

import json

import pytest
from test_hosted import act, order, publish, workspace
from test_hosted import market as market

from hivelane.config import Settings
from hivelane.modules.hosted import fleet, runner


@pytest.mark.parametrize(
    "reply,postpone",
    [
        ({"error": "busy", "started": False}, True),
        ({"error": "busy", "started": 0}, False),
        ({"error": "busy", "started": True}, False),
        ({"error": "python_disabled"}, False),
        ({}, False),
    ],
)
def test_only_exact_not_started_on_turn_allows_retry(tmp_path, monkeypatch, reply, postpone):
    class Response:
        status = 503

        def request(self, *args):
            pass

        def read(self, *args):
            return json.dumps(reply).encode()

        def close(self):
            pass

        def getresponse(self):
            return self

    settings = Settings(
        data_dir=tmp_path,
        hosted_fleet_url="http://127.0.0.1:8888",
        hosted_fleet_key="a" * 40,
        hosted_skill_key="a" * 43 + "=",
    )
    monkeypatch.setattr(fleet.http.client, "HTTPConnection", lambda *a, **kw: Response())
    for operation in ("assign", "turn"):
        with pytest.raises(fleet.Busy if postpone and operation == "turn" else ValueError):
            fleet._call(settings, operation, {}, 3)


@pytest.mark.parametrize("final", ["cancel", "exhaust", "success", "lost", "expired"])
def test_busy_turn_is_durable_fenced_and_bounded(market, monkeypatch, final):
    seller, buyer, *_ = market
    service = buyer.app.state.hosted
    db = service.database
    job = order(buyer, publish(seller)).json()["id"]
    # The fixture starts a local runner. Disable wakeup and drive each claim explicitly.
    monkeypatch.setattr(service, "wake_if_accepted", lambda _: None)
    act(seller, job, "approve").raise_for_status()
    with db.connect() as c:
        c.execute("UPDATE hosted_tasks SET worker_id='test' WHERE id=?", (job,))
    seen = []

    def turn(settings, row, *args):
        seen.append(row["turn_id"])
        if final == "lost":
            raise TimeoutError()
        if len(seen) < 3 or final != "success":
            raise fleet.Busy()
        return json.dumps(dict(type="delivery", body="Keep the same cart ID."))

    monkeypatch.setattr(fleet, "turn", turn)

    def run():
        return runner.process(db, service.settings, service.cipher)

    def due():
        with db.connect() as c:
            c.execute("UPDATE hosted_tasks SET lease_until=0 WHERE id=?", (job,))

    if final == "expired":
        row, lease, _ = runner.claim(db)
        due()
        assert run()
        runner.finish(db, row, lease, "delivery", "Stale result")
        assert not seen
    else:
        assert run()
        if final != "lost":
            assert workspace(buyer)["wallet"]["held"] == 1 and not run()
            if final == "cancel":
                act(buyer, job, "cancel").raise_for_status()
            else:
                for _ in range(2):
                    due()
                    assert run()
                assert len(seen) == 3 and len(set(seen)) == 1
    assert not run()
    wallet = workspace(buyer)["wallet"]
    assert wallet["held"] == 0 and wallet["available"] == (99 if final == "success" else 100)
    if final == "lost":
        assert len(seen) == 1
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM hosted_busy").fetchone()


@pytest.mark.parametrize("n", [0, 9, -1, True])
def test_hosted_slots_are_bounded(tmp_path, n):
    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, hosted_concurrency=n)
