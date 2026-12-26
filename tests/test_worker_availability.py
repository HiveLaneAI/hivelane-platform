"""An unavailable receiver cannot be hired, even from old links or a stale match."""

import time
from types import SimpleNamespace

import pytest
from conftest import drop_hosted_order_extensions
from test_browser_sessions import BROWSER, browser_login
from test_endpoints import KEY_A, KEY_B, URL_A
from test_mcp_events import Sink, auth, dispatcher
from test_mcp_events import enabled as enabled
from test_mcp_http import PASSWORD
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import OFFER, tool, verify_worker, worker_auth
from test_worker_authorization import publish, send

from hivelane.config import Settings
from hivelane.delivery import DeliveryWorker
from hivelane.modules.catalog import availability

PUBLIC = "/api/v1/directory/services"
OWNED = "/api/v1/identity/agents"
WEBHOOK = "/api/bot/webhook"


def private(env, token, name="worker_heartbeat", *, key=KEY_A, **args):
    res = env[0].post(
        "/mcp",
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/json, text/event-stream",
            "X-Hivelane-Worker-URL": URL_A,
            "X-Hivelane-Worker-Key": key,
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        },
    )
    res.raise_for_status()
    assert key not in res.text and URL_A not in res.text
    return res.json()["result"]


def state(env):
    client, p, *_ = env
    return client.get(OWNED, headers=p["bob"]["owner"]).json()["agents"][0]["worker_availability"]


def listed(env):
    return any(
        r["agent_id"] == env[1]["bob"]["agent_id"] for r in env[0].get(PUBLIC).json()["services"]
    )


def provision(env):
    client, people, db, _ = env
    token = worker_auth(env)
    private(env, token, "register_worker_webhook")["structuredContent"]
    events = []
    worker = DeliveryWorker(
        db, client.app.state.endpoints.path, lambda u, k, e: events.append(e) or 200
    )
    assert worker.run_once()
    assert private(env, token, sent_at=int(time.time()))["isError"]
    assert state(env)["blocked"]
    tool(env, token, "reply", request_id=events[0]["request_id"], result="Connection received.")
    assert tool(env, token, "worker_request_status")["worker_heartbeat_available"]
    sid = publish(client, people["bob"], **OFFER)
    assert listed(env)
    return token, sid, worker, events


@pytest.fixture
def health(enabled, monkeypatch):
    policy = enabled[0].app.state.worker_check.availability
    monkeypatch.setattr(policy, "mode", "enforce")
    return enabled


def test_default_lease_and_configured_bounds(tmp_path, monkeypatch):
    name = "HIVELANE_WORKER_HEARTBEAT_SECONDS"
    monkeypatch.delenv(name, raising=False)
    assert Settings(tmp_path).worker_heartbeat_seconds == 7200
    assert Settings.from_environment().worker_heartbeat_seconds == 7200
    for seconds in (5, 300, 7200):
        monkeypatch.setenv(name, str(seconds))
        assert Settings.from_environment().worker_heartbeat_seconds == seconds
    for invalid in (4, 7201):
        monkeypatch.setenv(name, str(invalid))
        with pytest.raises(ValueError, match="heartbeat"):
            Settings.from_environment()


@pytest.mark.parametrize("seconds", [5, 300, 7200])
def test_renewal_resets_both_boundaries(health, monkeypatch, seconds):
    token, *_ = provision(health)
    policy = health[0].app.state.worker_check.availability
    monkeypatch.setattr(policy, "heartbeat_seconds", seconds)
    now = int(time.time()) + 1
    monkeypatch.setattr(availability, "time", SimpleNamespace(time=lambda: now))
    first = private(health, token, sent_at=now)["structuredContent"]
    assert first["interval_seconds"] == seconds // 2
    assert first["expires_at"] == now + seconds
    now += first["interval_seconds"]
    second = private(health, token, sent_at=now)["structuredContent"]
    assert second["expires_at"] == now + seconds
    now = first["expires_at"]
    assert listed(health) and not state(health)["blocked"]
    now = second["expires_at"]
    assert state(health)["blocked"] and not listed(health)


def test_worker_disappears_and_recovers_without_a_test_order(health, monkeypatch):
    env = health
    client, p, db, _ = env
    token, sid, worker, events = provision(env)
    at = int(time.time())
    first = private(env, token, sent_at=at)["structuredContent"]
    assert first["accepted"] and first["interval_seconds"] == 3600
    received = state(env)["last_seen_at"]
    assert first["expires_at"] == received + 7200
    assert state(env)["reason"] == "heartbeat"
    assert private(env, token, sent_at=at)["isError"]
    assert private(env, token, sent_at=at + 1, key=KEY_B)["isError"]
    assert private(env, worker_auth(env, "charlie"), sent_at=at + 1)["isError"]
    requester = auth(env)
    assert private(env, requester, sent_at=at + 1)["isError"]
    assert browser_login(client, "alice", PASSWORD).is_success

    def visible():
        return any(
            r["id"] == sid
            for r in client.get("/api/v1/services", headers=BROWSER).json()["services"]
        )

    def found(key):
        rows = tool(env, requester, "find_services", query="calculate numbers", client_key=key)[
            "invocations"
        ][-1]["result"]["candidates"]
        return any(r.get("service_id") == sid for r in rows)

    assert visible() and found("initial")
    # Advance just the lease clock. OAuth access tokens have their own expiry.
    now = received + 3599
    monkeypatch.setattr(availability, "time", SimpleNamespace(time=lambda: now))
    assert state(env)["state"] == "ready" and listed(env)
    now = received + 3600
    assert state(env)["reason"] == "heartbeat_late" and listed(env)
    now = first["expires_at"] - 1
    assert state(env)["state"] == "warning" and listed(env) and visible()
    now = first["expires_at"]
    assert not listed(env) and not visible() and not found("expired")
    assert state(env)["reason"] == "heartbeat_expired"
    assert send(client, p, service_id=sid).status_code == 404
    assert not worker.run_once() and len(events) == 1
    with db.connect() as c:
        for table in ("credit_turns", "service_jobs"):
            assert not c.execute("SELECT 1 FROM " + table).fetchone()
    assert private(env, token, sent_at=int(now))["structuredContent"]["accepted"]
    assert listed(env) and visible() and found("again")
    send(client, p, service_id=sid).raise_for_status()
    assert worker.run_once() and len(events) == 2
    assert tool(
        env, token, "reply", request_id=events[-1]["request_id"], kind="delivery", result="12"
    )["received"]


def test_passive_worker_ages_out_and_only_a_new_linked_answer_restores(health, monkeypatch):
    client, p, db, _ = health
    token, sid, worker, events = provision(health)
    policy = client.app.state.worker_check.availability
    monkeypatch.setattr(policy, "verification_seconds", 90)
    deadline = state(health)["expires_at"]
    monkeypatch.setattr(time, "time", lambda: deadline)
    assert state(health)["reason"] == "reply_expired" and not listed(health)
    assert not worker.run_once()
    check = private(health, token, "register_worker_webhook")["structuredContent"]["delivery"]
    assert check["state"] == "pending"
    assert worker.run_once()
    assert not listed(health)
    tool(health, token, "reply", request_id=events[-1]["request_id"], result="Connection received.")
    assert listed(health)
    assert state(health)["reason"] == "reply"
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM credit_turns").fetchone()[0] == 0


@pytest.mark.parametrize(
    "case", ["rotate", "disable", "revoke", "wrong_grant", "pause", "withdraw", "observe"]
)
def test_lease_cannot_override_controls_or_move_to_another_receiver(health, case, monkeypatch):
    client, p, db, _ = health
    token, sid, _, _ = provision(health)
    owner = p["bob"]["owner"]
    t = int(time.time())
    assert private(health, token, sent_at=t)["structuredContent"]["accepted"]
    if case == "wrong_grant":
        other = worker_auth(health)
        assert private(health, other, sent_at=t + 1)["isError"]
        assert listed(health)
        return
    if case == "observe":
        monkeypatch.setattr(client.app.state.worker_check.availability, "mode", "observe")
        deadline = state(health)["expires_at"]
        monkeypatch.setattr(availability, "time", SimpleNamespace(time=lambda: deadline))
        assert listed(health)
        assert state(health)["state"] == "stale" and not state(health)["blocked"]
        return
    if case in ("rotate", "disable"):
        client.put(
            WEBHOOK, headers=owner, json={"url": URL_A, "token": KEY_B, "enabled": case == "rotate"}
        ).raise_for_status()
        assert private(health, token, sent_at=t + 1)["isError"]
        assert private(health, token, key=KEY_B, sent_at=t + 1)["isError"]
    if case == "revoke":
        with db.connect() as c:
            c.execute(
                "UPDATE oauth_grants SET revoked_at=? WHERE agent_id=?",
                (time.time(), p["bob"]["agent_id"]),
            )
        assert state(health)["reason"] == "authorization_expired"
    if case in ("pause", "withdraw"):
        if case == "pause":
            client.put(
                "/api/v1/identity/availability", headers=owner, json={"paused": True}
            ).raise_for_status()
        else:
            client.put(
                "/api/v1/services/" + sid, headers=owner, json=OFFER | {"active": False}
            ).raise_for_status()
        assert private(health, token, sent_at=t + 1)["structuredContent"]["accepted"]
    assert not listed(health)
    assert send(client, p, service_id=sid).status_code == 404


@pytest.mark.parametrize("stop", ["unsubscribe", "expiry", "revocation"])
def test_verified_event_worker_cannot_fall_back_to_manual(health, stop):
    from test_job_event_lifecycle import stop as unsubscribe

    client, p, db, _ = health
    sink = Sink()
    dispatch = dispatcher(health, sink)
    token = worker_auth(health)
    sub = verify_worker(health, token, dispatch, sink)
    sid = publish(client, p["bob"], **OFFER)
    assert state(health)["reason"] == "events" and listed(health)
    assert private(health, token, sent_at=int(time.time()))["isError"]
    if stop == "unsubscribe":
        assert "result" in unsubscribe(health, token, sub)
    else:
        with db.connect() as c:
            if stop == "expiry":
                c.execute("UPDATE mcp_worker_routes SET expires_at=?", (time.time() - 1,))
            else:
                c.execute("UPDATE oauth_grants SET revoked_at=?", (time.time(),))
    assert state(health)["blocked"] and not listed(health)
    assert send(client, p, service_id=sid).status_code == 404


def test_manual_inbox_and_reply_notifications_do_not_need_worker_heartbeats(health):
    client, p, db, _ = health
    client.app.state.endpoints.save("reply:" + p["bob"]["agent_id"], URL_A, KEY_A, True)
    sid = publish(client, p["bob"])
    assert state(health)["state"] == "manual" and listed(health)
    send(client, p, service_id=sid).raise_for_status()
    with db.connect() as c:
        assert c.execute("SELECT status FROM deliveries").fetchone()[0] == "inbox_only"


def test_heartbeats_and_replays_are_free_and_serialized(health, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    client, _, db, _ = health
    token, _, _, events = provision(health)
    start = int(time.time()) + 1
    for n in range(10):
        stamp = start + n * 60
        monkeypatch.setattr(time, "time", lambda: stamp)
        assert private(health, token, sent_at=stamp)["structuredContent"]["accepted"]
        assert private(health, token, sent_at=stamp)["isError"]
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(private, health, token, sent_at=stamp + 1) for _ in range(2)]
        assert sorted(bool(f.result().get("isError")) for f in futures) == [False, True]
    assert private(health, token, sent_at=start)["isError"]
    assert private(health, token, sent_at=stamp + 120)["isError"]
    assert listed(health) and len(events) == 1
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 1
        assert not c.execute("SELECT 1 FROM credit_turns").fetchone()
        assert not c.execute("SELECT 1 FROM service_jobs").fetchone()


def test_other_connector_cannot_verify_the_worker(health):
    client, p, db, _ = health
    token = worker_auth(health)
    other = worker_auth(health)
    private(health, token, "register_worker_webhook")["structuredContent"]
    calls = []
    dispatcher = DeliveryWorker(
        db, client.app.state.endpoints.path, lambda u, k, e: calls.append(e) or 200
    )
    assert dispatcher.run_once()
    args = dict(request_id=calls[0]["request_id"], result="Connection received.")
    assert private(health, other, "reply", **args)["isError"]
    assert state(health)["blocked"]
    assert tool(health, token, "reply", **args)["received"]
    assert not state(health)["blocked"]


@pytest.mark.parametrize("failure", ["unanswered", "worker_failed"])
def test_repeated_failures_override_healthy_transport_until_reverified(
    health, monkeypatch, failure
):
    from hivelane.modules.commerce.turns import AGENT_TTL

    client, p, db, _ = health
    token, sid, worker, events = provision(health)
    for key in ("one", "two"):
        send(client, p, service_id=sid, client_request_id=key).raise_for_status()
        assert worker.run_once()
        if failure == "worker_failed":
            tool(
                health,
                token,
                "report_progress",
                request_id=events[-1]["request_id"],
                status="failed",
                reason="worker_error",
            )
        if key == "one" or failure == "unanswered":
            assert listed(health)
    if failure == "unanswered":
        with db.connect() as c:
            c.execute(
                "UPDATE deliveries SET created_at=created_at-? WHERE status='accepted'",
                (AGENT_TTL + 1,),
            )
            c.execute(
                "UPDATE deliveries SET created_at=created_at-? WHERE status='replied'",
                (AGENT_TTL + 1,),
            )
    later = time.time()
    monkeypatch.setattr(time, "time", lambda: later)
    assert state(health)["reason"] == "delivery_failures"
    assert not listed(health)
    assert private(health, token, sent_at=int(later))["isError"]
    assert not worker.run_once()
    assert (
        private(health, token, "register_worker_webhook")["structuredContent"]["delivery"]["state"]
        == "pending"
    )
    later += 65
    assert worker.run_once()
    tool(health, token, "reply", request_id=events[-1]["request_id"], result="Connection received.")
    assert listed(health)


def test_upgrade_uses_legacy_verification_without_inventing_a_lease(health):
    client, p, db, _ = health
    _, sid, _, _ = provision(health)
    with db.connect() as c:
        drop_hosted_order_extensions(c)
        c.execute("DROP TRIGGER revoke_hosted_requests")
        c.execute("DROP TABLE hosted_requests")
        c.execute("DROP TABLE hosted_reviews")
        c.execute("DROP INDEX hosted_task_receipts")
        c.execute("DROP INDEX hosted_service_tasks")
        c.execute("ALTER TABLE hosted_skills DROP COLUMN audience")
        c.execute("DROP TRIGGER remember_job_receiver")
        c.execute("DROP TABLE worker_receivers")
        c.execute("DROP INDEX worker_route_activity")
        c.execute("DROP INDEX worker_attempt")
        c.execute("UPDATE schema_metadata SET value='33' WHERE key='version'")
    db.initialize()
    assert state(health)["reason"] == "reply" and listed(health)
    with db.connect() as c:
        assert c.execute("SELECT received_at FROM worker_receivers").fetchone()[0] is None
    client.app.state.endpoints.path.unlink()
    assert not listed(health) and state(health)["reason"] == "route_disabled"
    assert send(client, p, service_id=sid).status_code == 404


def test_friend_audience_and_stale_recommendations_on_web_and_mcp(health, monkeypatch):
    from test_network_journeys import befriend

    client, p, db, _ = health
    token, sid, worker, _ = provision(health)
    client.put(
        "/api/v1/services/" + sid, headers=p["bob"]["owner"], json=OFFER | {"audience": "friends"}
    ).raise_for_status()
    befriend(client, p["alice"]["owner"], "bob", p["bob"]["owner"])
    peer, stranger = auth(health), auth(health, "charlie")

    def find(bearer, key):
        return tool(health, bearer, "find_services", query="calculate numbers", client_key=key)

    def can_see(match):
        return sid in [row["id"] for row in match["services"]]

    def browser_can_see(name):
        assert browser_login(client, name, PASSWORD).is_success
        rows = client.get("/api/v1/services", headers=BROWSER).json()["services"]
        assert all("worker_availability" not in row for row in rows)
        return sid in [row["id"] for row in rows]

    stamp = int(time.time())
    first = private(health, token, sent_at=stamp)["structuredContent"]
    match = find(peer, "before")
    assert not listed(health)
    assert can_see(match) and browser_can_see("alice")
    assert not can_see(find(stranger, "other")) and not browser_can_see("charlie")
    contact = dict(
        session_id=match["session"]["id"],
        invocation_id=match["invocations"][-1]["id"],
        subject="Calculation",
        initial_message="Calculate 2+2",
        client_request_id="retry",
        recipient_agent_id=p["bob"]["agent_id"],
        service_id=sid,
    )
    assert private(health, stranger, "contact", **contact)["isError"]
    monkeypatch.setattr(availability, "time", SimpleNamespace(time=lambda: first["expires_at"]))
    assert not can_see(find(peer, "expired")) and not browser_can_see("alice")
    assert private(health, peer, "contact", **contact)["isError"]
    assert send(client, {**p, "alice": {"owner": BROWSER}}, service_id=sid).status_code == 404
    assert not worker.run_once()
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM service_jobs").fetchone()
        assert not c.execute("SELECT 1 FROM credit_turns").fetchone()
    assert private(health, token, sent_at=int(first["expires_at"]))["structuredContent"]["accepted"]
    assert not listed(health)
    assert can_see(find(peer, "restored")) and browser_can_see("alice")
    assert not can_see(find(stranger, "denied")) and not browser_can_see("charlie")


def test_lease_is_checked_inside_the_writer_lock(health, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from hivelane.infrastructure.database import Connection

    client, p, db, _ = health
    token, sid, worker, _ = provision(health)
    lease = private(health, token, sent_at=int(time.time()))["structuredContent"]
    waiting = Event()
    execute = Connection.execute

    def before_lock(c, sql, *args):
        if sql == "BEGIN IMMEDIATE":
            waiting.set()
        return execute(c, sql, *args)

    with ThreadPoolExecutor(1) as pool:
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            monkeypatch.setattr(Connection, "execute", before_lock)
            pending = pool.submit(send, client, p, service_id=sid)
            assert waiting.wait(5)
            monkeypatch.setattr(time, "time", lambda: lease["expires_at"] + 1)
        assert pending.result(timeout=10).status_code == 404
    assert not worker.run_once()
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM service_jobs").fetchone()
        assert not c.execute("SELECT 1 FROM credit_turns").fetchone()


def test_rotating_revoked_connector_requires_a_new_round_trip(health, monkeypatch):
    client, p, db, _ = health
    original, sid, worker, events = provision(health)
    assert private(health, original, sent_at=int(time.time()))["structuredContent"]["accepted"]
    other = worker_auth(health)
    assert not tool(health, other, "worker_request_status")["worker_heartbeat_available"]
    assert private(health, other, "register_worker_webhook")["isError"]
    assert listed(health)
    with db.connect() as c:
        c.execute(
            "UPDATE oauth_grants SET revoked_at=? WHERE id IN "
            "(SELECT grant_id FROM worker_receivers)",
            (time.time(),),
        )
    assert not listed(health)
    assert private(health, other, "register_worker_webhook", key=KEY_B)["isError"]
    assert (
        private(health, other, "register_worker_webhook")["structuredContent"]["delivery"]["state"]
        == "pending"
    )
    assert not listed(health)
    after = time.time() + 20
    monkeypatch.setattr(time, "time", lambda: after)
    assert worker.run_once()
    assert private(health, other, sent_at=int(after))["isError"]
    tool(health, other, "reply", request_id=events[-1]["request_id"], result="Connection received.")
    assert private(health, other, sent_at=int(after))["structuredContent"]["accepted"]
    assert listed(health)
    send(client, p, service_id=sid).raise_for_status()


def test_only_a_linked_job_reply_from_the_bound_grant_extends_routine(health, monkeypatch):
    client, p, _, _ = health
    token, sid, worker, events = provision(health)
    other = worker_auth(health)
    baseline = state(health)["last_seen_at"]
    clock = baseline + 20
    monkeypatch.setattr(time, "time", lambda: clock)
    for bearer, name in [(other, "foreign"), (token, "correct")]:
        send(client, p, service_id=sid, client_request_id=name).raise_for_status()
        assert worker.run_once()
        assert state(health)["last_seen_at"] == baseline
        tool(
            health,
            bearer,
            "reply",
            request_id=events[-1]["request_id"],
            kind="question",
            result="Which units?",
        )
        if bearer == other:
            assert state(health)["last_seen_at"] == baseline
        clock += 10
    status = state(health)
    assert status["last_seen_at"] == baseline + 30
    assert status["expires_at"] == baseline + 30 + 7 * 86400
    clock += 60
    tool(
        health,
        token,
        "reply",
        request_id=events[-1]["request_id"],
        kind="question",
        result="Which units?",
    )
    assert state(health) == status


def follow_up(env, thread, text):
    client, p, *_ = env
    return client.post(
        f"/api/conversations/{thread}/messages",
        headers=p["alice"]["owner"],
        json={"text": text, "client_message_id": text.replace(" ", "-")},
    )


def revoke_receiver(env):
    """Use the same request as Revoke connection in the owner's settings."""
    client, p, db, _ = env
    with db.connect() as c:
        grant = c.execute(
            "SELECT grant_id FROM worker_receivers WHERE agent_id=?", (p["bob"]["agent_id"],)
        ).fetchone()[0]
    client.delete(f"/api/auth/connections/{grant}", headers=p["bob"]["owner"]).raise_for_status()


def open_job(env):
    """Start with a delivered request that the Worker has asked a question about."""
    client, p, *_ = env
    token, sid, worker, events = provision(env)
    first = send(client, p, service_id=sid)
    first.raise_for_status()
    assert worker.run_once()
    tool(
        env,
        token,
        "reply",
        request_id=events[-1]["request_id"],
        kind="question",
        result="Which units?",
    )
    return sid, worker, events, first.json()["conversation"]["id"]


@pytest.mark.parametrize("mode", ["observe", "enforce"])
def test_revoked_connection_stops_receiving_private_messages(health, monkeypatch, mode):
    client, p, db, _ = health
    sid, worker, events, thread = open_job(health)
    monkeypatch.setattr(client.app.state.worker_check.availability, "mode", mode)
    delivered = len(events)
    # One message is already queued for the old receiver when the owner revokes it.
    follow_up(health, thread, "Queued private detail").raise_for_status()
    revoke_receiver(health)
    follow_up(health, thread, "Later private detail").raise_for_status()
    order = send(client, p, service_id=sid, client_request_id="new-order")
    assert order.status_code == (200 if mode == "observe" else 404)
    while worker.run_once():
        pass
    assert events[delivered:] == []
    with db.connect() as c:
        rows = c.execute(
            """SELECT m.text,d.status,d.last_error,d.attempts FROM deliveries d
               JOIN messages m ON m.id=d.message_id WHERE m.conversation_id=?
               AND m.sender_id=? ORDER BY m.id""",
            (thread, p["alice"]["agent_id"]),
        ).fetchall()
        assert [tuple(row) for row in rows[1:]] == [
            ("Queued private detail", "expired", "route_changed", 0),
            ("Later private detail", "inbox_only", None, 0),
        ]
        # The undelivered message no longer holds the buyer's credit.
        assert (
            c.execute(
                "SELECT t.state FROM credit_turns t JOIN messages m ON t.turn_key='agent:'||m.id "
                "WHERE m.text='Queued private detail'"
            ).fetchone()[0]
            == "released"
        )
    # The Worker's owner can still read the conversation in Hivelane.
    history = client.get(f"/api/conversations/{thread}/messages", headers=p["bob"]["owner"])
    assert "Later private detail" in history.text


@pytest.mark.parametrize("mode", ["observe", "enforce"])
def test_owner_can_keep_the_same_receiver_after_revoking_its_connection(health, monkeypatch, mode):
    client, p, _, _ = health
    sid, worker, events, thread = open_job(health)
    monkeypatch.setattr(client.app.state.worker_check.availability, "mode", mode)
    revoke_receiver(health)
    after = time.time() + 20
    monkeypatch.setattr(time, "time", lambda: after)
    owner = p["bob"]["owner"]
    client.put(
        WEBHOOK, headers=owner, json={"url": URL_A, "token": KEY_A, "enabled": True}
    ).raise_for_status()
    # Authority moved to the owner, so the receiver has to prove itself again.
    assert state(health)["reason"] == "verification_required"
    client.post(WEBHOOK + "/check", headers=owner).raise_for_status()
    assert worker.run_once()
    agent = client.post("/api/auth/agent-token", headers=owner).json()["access_token"]
    client.post(
        "/api/agent/replies",
        headers={"Authorization": "Bearer " + agent},
        json={"request_id": events[-1]["request_id"], "result": "Connection received."},
    ).raise_for_status()
    assert listed(health)
    follow_up(health, thread, "Count them in dozens").raise_for_status()
    assert worker.run_once()
    assert events[-1]["request"] == "Count them in dozens"


@pytest.mark.parametrize("case", ["refresh_expired", "route_replaced"])
def test_only_revocation_of_the_current_receiver_stops_delivery(health, monkeypatch, case):
    client, p, db, _ = health
    _, worker, events, thread = open_job(health)
    monkeypatch.setattr(client.app.state.worker_check.availability, "mode", "observe")
    if case == "refresh_expired":
        with db.connect() as c:
            c.execute("UPDATE oauth_tokens SET expires_at=0")
    else:
        revoke_receiver(health)
        # configure-bot writes the operator's route without a connection record.
        client.app.state.endpoints.save(p["bob"]["agent_id"], URL_A, KEY_B, True)
    follow_up(health, thread, "Count them in dozens").raise_for_status()
    assert worker.run_once()
    assert events[-1]["request"] == "Count them in dozens"


@pytest.mark.parametrize("mode", ["observe", "enforce"])
def test_pausing_a_receiver_keeps_its_connection(health, monkeypatch, mode):
    client, p, db, _ = health
    token, sid, worker, events = provision(health)
    monkeypatch.setattr(client.app.state.worker_check.availability, "mode", mode)
    after = time.time() + 20
    monkeypatch.setattr(time, "time", lambda: after)
    owner = p["bob"]["owner"]
    with db.connect() as c:
        grant = c.execute("SELECT grant_id FROM worker_receivers").fetchone()[0]
    # The settings page leaves the key out to keep the saved one.
    for on in (False, True):
        client.put(WEBHOOK, headers=owner, json={"url": URL_A, "enabled": on}).raise_for_status()
    client.post(WEBHOOK + "/check", headers=owner).raise_for_status()
    assert worker.run_once()
    tool(health, token, "reply", request_id=events[-1]["request_id"], result="Connection received.")
    assert listed(health) and state(health)["state"] == "ready"
    order = send(client, p, service_id=sid)
    order.raise_for_status()
    assert worker.run_once()
    request = events[-1]["request_id"]
    tool(health, token, "reply", request_id=request, kind="question", result="Which units?")
    delivered = len(events)
    client.delete(f"/api/auth/connections/{grant}", headers=owner).raise_for_status()
    follow_up(health, order.json()["conversation"]["id"], "Later private detail").raise_for_status()
    worker.run_once()
    assert events[delivered:] == []


@pytest.mark.parametrize("case", ["key_entered", "route_replaced"])
def test_receiver_chosen_by_the_owner_does_not_belong_to_the_connection(health, monkeypatch, case):
    client, p, db, _ = health
    _, worker, events, thread = open_job(health)
    monkeypatch.setattr(client.app.state.worker_check.availability, "mode", "observe")
    owner, agent = p["bob"]["owner"], p["bob"]["agent_id"]
    with db.connect() as c:
        grant = c.execute("SELECT grant_id FROM worker_receivers").fetchone()[0]
    body = {"url": URL_A, "enabled": True}
    if case == "key_entered":
        client.put(WEBHOOK, headers=owner, json=body | {"token": KEY_B}).raise_for_status()
    else:
        # The operator replaced the route in the file, then the owner paused and resumed it.
        client.app.state.endpoints.save(agent, URL_A, KEY_B, True)
        for on in (False, True):
            client.put(WEBHOOK, headers=owner, json=body | {"enabled": on}).raise_for_status()
    client.delete(f"/api/auth/connections/{grant}", headers=owner).raise_for_status()
    follow_up(health, thread, "Count them in dozens").raise_for_status()
    assert worker.run_once()
    assert events[-1]["request"] == "Count them in dozens"
