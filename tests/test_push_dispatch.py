"""Commit-driven dispatch, retry deadlines and transport acknowledgements."""

import asyncio
import time
from types import SimpleNamespace

import pytest
from test_worker_authorization import publish, send, setup
from test_workspace_actors import login

from hivelane.delivery import DeliveryWorker
from hivelane.modules.messaging.event_routes import StreamResult


def dispatcher(pilot, sender):
    client, _, _ = pilot
    worker, _ = setup(pilot)
    events = SimpleNamespace(streams={}, purge=lambda *_: None)
    return DeliveryWorker(
        client.app.state.messaging.database,
        worker.config_path,
        sender,
        events=events,
        concurrency=1,
    )


def test_signal_only_for_committed_pending_delivery(pilot):
    client, people, _ = pilot
    worker = dispatcher(pilot, None)
    service = publish(client, people["bob"])

    async def check():
        with worker.database.delivery_notifications() as ready:
            send(client, people, service_id=service).raise_for_status()
            await asyncio.wait_for(ready.wait(), timeout=2)
            ready.clear()
            with pytest.raises(RuntimeError, match="aborted"):
                with worker.database.connect() as c:
                    c.mark_delivery(c.execute("SELECT message_id FROM deliveries").fetchone()[0])
                    assert c.has_pending_delivery()
                    raise RuntimeError("aborted")
            # An idempotent replay and an unrelated private message produce
            # no signal even though a previous pending delivery still exists.
            send(client, people, service_id=service).raise_for_status()
            send(client, people, client_request_id="private").raise_for_status()
            await asyncio.sleep(0)
            assert not ready.is_set()

    asyncio.run(check())


def test_idle_dispatch_wakes_for_approval_and_stops(pilot):
    client, people, _ = pilot

    async def check():
        stopped = asyncio.Event()
        delivered = asyncio.Event()
        idle = asyncio.Event()
        loop = asyncio.get_running_loop()
        claims = []

        def deliver(*args):
            loop.call_soon_threadsafe(delivered.set)
            return 200

        worker = dispatcher(pilot, deliver)
        claim = worker.claim

        def count_claims():
            row = claim()
            claims.append(row is not None)
            if not row:
                loop.call_soon_threadsafe(idle.set)
            return row

        worker.claim = count_claims
        service = publish(client, people["bob"], acceptance="manual")
        task = asyncio.create_task(worker.run(stopped))
        try:
            await asyncio.wait_for(idle.wait(), timeout=2)
            job = send(client, people, service_id=service).json()["conversation"]
            assert job["job_status"] == "pending"
            # Longer than the legacy 500 ms scan. No polling and no attempt
            # for the temporary pending row suppressed by manual approval.
            await asyncio.sleep(0.65)
            assert claims == [False]
            assert not delivered.is_set()
            owner = login(client, people["bob"], "bob")
            idle.clear()
            client.post(
                f"/api/conversations/{job['id']}/decision",
                headers=owner,
                json={"decision": "approve"},
            ).raise_for_status()
            await asyncio.wait_for(delivered.wait(), timeout=2)
            await asyncio.wait_for(idle.wait(), timeout=2)
            assert claims.count(True) == 1
        finally:
            stopped.set()
            await asyncio.wait_for(task, timeout=2)
        with worker.database.delivery_notifications():
            pass  # Closing the dispatcher releases the listener.

    asyncio.run(check())


def test_startup_recovers_lease_and_retries_on_deadline(pilot):
    client, people, db = pilot
    attempts = []

    async def check():
        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()

        def deliver(url, token, payload):
            attempts.append((payload["conversation_id"], time.time()))
            if len(attempts) == 2:
                loop.call_soon_threadsafe(stopped.set)
            return 200

        worker = dispatcher(pilot, deliver)
        service = publish(client, people["bob"])
        lease, retry = [
            send(client, people, service_id=service, client_request_id=key).json()["conversation"][
                "id"
            ]
            for key in ("lease", "retry")
        ]
        # Newer dispatchers serialize each recipient. Record a first failure
        # while the first job is pending, then abandon its second sibling.
        assert DeliveryWorker(db, worker.config_path, lambda *_: 503).run_once()
        abandoned = worker.claim()
        assert abandoned["conversation_id"] == retry
        # Shorten durable deadlines without enqueueing any new messages.
        now = time.time()
        with db.connect() as c:
            c.execute("UPDATE deliveries SET lease_until=? WHERE status='in_flight'", (now + 0.08,))
            c.execute(
                "UPDATE deliveries SET next_attempt_at=? WHERE status='pending'", (now + 0.14,)
            )
        await asyncio.wait_for(worker.run(stopped), timeout=3)
        assert [item[0] for item in attempts] == [retry, lease]
        assert attempts[0][1] >= now + 0.08
        assert attempts[1][1] >= now + 0.14
        with db.connect() as c:
            assert (
                c.execute(
                    "SELECT COUNT(*) FROM deliveries WHERE status='accepted' AND attempts=2"
                ).fetchone()[0]
                == 2
            )

    asyncio.run(check())


@pytest.mark.parametrize(
    "endpoint,code,expected",
    [
        ("mcp-event:push_local", StreamResult.WRITTEN, "accepted"),
        ("mcp-event:push_closed", StreamResult.CLOSED, "expired"),
        ("mcp-event:sub_webhook", None, "pending"),
    ],
)
def test_only_push_accepts_delivery_without_http_status(pilot, endpoint, code, expected):
    client, people, db = pilot
    worker = dispatcher(pilot, None)
    service = publish(client, people["bob"])
    send(client, people, service_id=service).raise_for_status()
    # Exercise the receipt writer in isolation with an already claimed row.
    row = worker.claim()
    worker.claim = lambda: {**row, "endpoint_key": endpoint}
    worker._dispatch = lambda *_: code
    assert worker.run_once()
    with db.connect() as c:
        delivery = c.execute("SELECT status,http_status FROM deliveries").fetchone()
        assert tuple(delivery) == (expected, None)
        record = c.execute("SELECT error,http_status FROM delivery_attempts").fetchone()
        assert record["http_status"] is None
        assert (record["error"] is None) == (expected == "accepted")
