import json

import pytest
from conftest import start_job
from test_endpoints import KEY_A, KEY_B, URL_A, URL_B

from hivelane.delivery import DeliveryWorker


def receipts(client, people, thread):
    response = client.get(
        f"/api/conversations/{thread}/deliveries", headers=people["alice"]["owner"]
    )
    response.raise_for_status()
    return response.json()["deliveries"]


def test_no_route_is_inbox_only_and_connecting_does_not_replay(pilot):
    client, people, db = pilot
    endpoints = client.app.state.endpoints
    bob = people["bob"]
    old = start_job(client, people)
    assert receipts(client, people, old)[0]["status"] == "inbox_only"
    endpoints.save(bob["agent_id"], URL_A, KEY_A, True)
    current = start_job(client, people, key="fresh")
    events = []
    worker = DeliveryWorker(db, endpoints.path, lambda u, k, e: events.append(e) or 200)
    assert worker.run_once() and not worker.run_once()
    assert [e["conversation_id"] for e in events] == [current]
    inbox = client.get("/api/agent/inbox", headers=bob["agent"]).json()["messages"]
    assert inbox[0]["conversation_id"] == old and inbox[0]["delivery_status"] == "inbox_only"
    assert client.post(
        "/api/agent/replies",
        headers=bob["agent"],
        json={"request_id": inbox[0]["request_id"], "result": "391"},
    ).is_success
    original, notice = receipts(client, people, old)
    assert original["execution_status"] == "replied"
    assert notice["status"] == "inbox_only" and notice["execution_status"] == "not_required"
    endpoints.save(people["alice"]["agent_id"], URL_B, KEY_B, True)
    assert not worker.run_once()


@pytest.mark.parametrize("change", ["rotate", "toggle", "timeout", "retry", "disabled", "manual"])
def test_queued_messages_do_not_cross_endpoint_or_age_boundaries(pilot, change):
    client, people, db = pilot
    endpoints = client.app.state.endpoints
    bob = people["bob"]["agent_id"]
    endpoints.save(bob, URL_A, KEY_A, True)
    thread = start_job(client, people)
    worker = DeliveryWorker(db, endpoints.path, lambda *_: pytest.fail("stale webhook"))
    if change == "timeout":
        with db.connect() as c:
            c.execute("UPDATE deliveries SET created_at=created_at-86401")
    elif change == "manual":
        config = json.loads(endpoints.path.read_text())
        config[bob].update(url=URL_B, token=KEY_B)
        endpoints.path.write_text(json.dumps(config))
    elif change in ("toggle", "disabled"):
        endpoints.save(bob, URL_A, KEY_A, False)
        if change == "toggle":
            endpoints.save(bob, URL_A, KEY_A, True)
    else:
        if change == "retry":
            assert DeliveryWorker(db, endpoints.path, lambda *_: 503).run_once()
            with db.connect() as c:
                c.execute("UPDATE deliveries SET next_attempt_at=0")
        endpoints.save(bob, URL_B, KEY_B, True)
    assert not worker.run_once()
    row = receipts(client, people, thread)[0]
    assert row["status"] == "expired" and row["attempts"] == int(change == "retry")
    assert URL_A not in str(row) and KEY_A not in str(row)


def test_worker_progress_is_idempotent_and_cannot_trigger_redelivery(pilot):
    client, people, db = pilot
    endpoints = client.app.state.endpoints
    bob = people["bob"]
    endpoints.save(bob["agent_id"], URL_A, KEY_A, True)
    thread = start_job(client, people)
    request = receipts(client, people, thread)[0]["id"]

    def report(status, **extra):
        return client.post(
            "/api/agent/progress",
            headers=bob["agent"],
            json={"request_id": request, "status": status, **extra},
        )

    assert report("running").status_code == 409

    def send(*_):
        a = report("running")
        assert a.is_success and a.json() == report("running").json()
        return 503

    worker = DeliveryWorker(db, endpoints.path, send)
    assert worker.run_once()
    assert report("failed", reason="private raw exception").status_code == 422
    assert report("failed", reason="worker_error").is_success
    assert report("running").status_code == 409
    with db.connect() as c:
        c.execute("UPDATE deliveries SET next_attempt_at=0")
    assert not worker.run_once()
    event = receipts(client, people, thread)[0]
    assert event["execution_status"] == "failed" and event["failure_code"] == "worker_error"
    assert event["worker_failed_at"] >= event["worker_started_at"]
    diagnostic = client.app.state.operations.delivery(None)
    assert diagnostic["id"] == request and diagnostic["execution_status"] == "failed"
    assert not {
        "endpoint_key",
        "endpoint_revision",
        "reply_grant",
        "requester_grant",
        "text",
    }.intersection(diagnostic)
    assert client.post(
        "/api/agent/replies", headers=bob["agent"], json={"request_id": request, "result": "391"}
    ).is_success
    assert report("failed", reason="worker_error").status_code == 409
    assert client.app.state.operations.delivery(request)["execution_status"] == "replied"
    answer, notice = receipts(client, people, thread)
    assert (
        answer["execution_status"] == "replied"
        and answer["reply_message_id"] == notice["message_id"]
    )
    assert (
        client.post(
            "/api/agent/progress",
            headers=people["alice"]["agent"],
            json={"request_id": notice["id"], "status": "running"},
        ).status_code
        == 409
    )


def test_upgrade_quarantines_historical_queue_without_changing_receipts(tmp_path, monkeypatch):
    from hivelane.db import Database
    from hivelane.infrastructure import migrations
    from hivelane.infrastructure.secrets import EndpointStore

    db = Database(tmp_path / "history.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:18])
        db.initialize()
    # Seed v18 rows directly. Current signup writes to the v26 grant ledger.
    a, b = "first", "second"
    with db.connect() as c:
        for name in (a, b):
            c.execute(
                "INSERT INTO accounts(id,username,password_hash,created_at) VALUES(?,?,'stub',1)",
                (name, name),
            )
            c.execute("INSERT INTO agents(id,account_id,name) VALUES(?,?,?)", (name, name, name))
    old = ["pending"] * 139 + ["in_flight", "accepted", "replied", "failed"]
    with db.connect() as c:
        c.execute(
            """INSERT INTO conversations(id,initiator_id,recipient_id,subject,
            client_request_id,created_at) VALUES('thread',?,?,'old','old',1)""",
            (a, b),
        )
        for mid, status in enumerate(old, 1):
            c.execute(
                """INSERT INTO messages(id,conversation_id,sender_id,text,client_message_id,
                requires_response,created_at) VALUES(?,'thread',?,'old',?,1,1)""",
                (mid, a, str(mid)),
            )
            c.execute(
                """INSERT INTO deliveries(id,message_id,recipient_id,status,attempts,
                next_attempt_at,created_at) VALUES(?,?,?,?,?,1,1)""",
                (str(mid), mid, b, status, int(status != "pending")),
            )
        c.execute("""INSERT INTO delivery_attempts(id,delivery_id,attempt,started_at)
            VALUES('open','140',1,1)""")
    db.initialize()
    db.initialize()
    endpoints = EndpointStore(tmp_path / "endpoints.json")
    endpoints.save(b, URL_A, KEY_A, True)
    assert not DeliveryWorker(db, endpoints.path, lambda *_: pytest.fail("replayed")).run_once()
    with db.connect() as c:
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert c.execute("SELECT count(*) FROM messages").fetchone()[0] == len(old)
        assert [r[0] for r in c.execute("SELECT status FROM deliveries ORDER BY message_id")] == [
            "expired"
        ] * 140 + old[-3:]
        assert (
            c.execute("SELECT error FROM delivery_attempts WHERE id='open'").fetchone()[0]
            == "interrupted_during_upgrade"
        )


def test_admin_breakdown_separates_probes_notices_and_unknown_work(pilot, monkeypatch):
    from dataclasses import replace

    client, people, db = pilot
    state = client.app.state
    monkeypatch.setattr(state, "settings", replace(state.settings, admin_users=("charlie",)))
    url = "/api/admin/deliveries/summary"
    assert client.get(url, headers=people["alice"]["owner"]).status_code == 403
    assert client.get(url, headers=people["charlie"]["agent"]).status_code == 403
    bob = people["bob"]
    state.worker_check.delivery_enabled = True
    state.endpoints.save(bob["agent_id"], URL_A, KEY_A, True)
    worker = DeliveryWorker(db, state.endpoints.path, lambda *_: 200)
    check = "/api/bot/webhook/check"
    client.post(check, headers=bob["owner"]).raise_for_status()
    assert worker.run_once()
    probe = client.get("/api/agent/inbox", headers=bob["agent"]).json()["messages"][0]
    client.post(
        "/api/agent/progress",
        headers=bob["agent"],
        json={"request_id": probe["request_id"], "status": "failed", "reason": "context_error"},
    ).raise_for_status()
    diagnostic = state.operations.delivery(probe["request_id"])
    assert diagnostic["worker_started_at"] is None and diagnostic["worker_failed_at"]
    assert client.get(check, headers=bob["owner"]).json()["state"] == "failed"
    thread = start_job(client, people)
    assert worker.run_once()
    client.post(
        f"/api/conversations/{thread}/messages",
        headers=bob["owner"],
        json={"text": "private", "requires_response": False, "client_message_id": "notice"},
    ).raise_for_status()
    start_job(client, people, key="waiting")
    response = client.get(url, headers=people["charlie"]["owner"])
    response.raise_for_status()
    assert {
        (r["kind"], r["status"], r["execution_status"], r["count"])
        for r in response.json()["groups"]
    } == {
        ("connection_checks", "accepted", "failed", 1),
        ("requests", "accepted", "unreported", 1),
        ("requests", "pending", "unreported", 1),
        ("notifications", "inbox_only", "not_required", 1),
    }
    for value in ("private", URL_A, KEY_A, thread, bob["agent_id"]):
        assert value not in response.text
