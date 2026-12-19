"""A signed channel is only useful when the correct Worker can answer."""

import time

import pytest
from test_mcp_events import Sink, auth, dispatcher, request, rpc
from test_mcp_events import enabled as enabled
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import JOB, OFFER, publish, verify_worker
from test_mcp_job_roundtrip import job_subscription as params
from test_mcp_job_roundtrip import raw_tool as call
from test_mcp_job_roundtrip import tool as payload
from test_mcp_job_roundtrip import worker_auth as worker


def stop(env, token, sub):
    return rpc(
        env[0],
        token,
        "events/unsubscribe",
        {
            "name": JOB,
            "arguments": sub["arguments"],
            "delivery": {"mode": "webhook", "url": sub["delivery"]["url"]},
        },
    )


def test_job_events_require_consent_and_verify_the_subscribing_grant(enabled):
    client, people, _, _ = enabled
    sink = Sink()
    send = dispatcher(enabled, sink)
    t = worker(enabled, purpose="both")
    info = rpc(client, t, "events/list")["result"]["events"]
    assert [x["name"] for x in info] == ["message.created", JOB]
    assert info[1]["inputSchema"]["required"] == ["agent_id"]
    sub = params(enabled)
    other = worker(enabled)
    for invalid in (auth(enabled), worker(enabled, setup=False), worker(enabled, identify=False)):
        assert rpc(client, invalid, "events/subscribe", sub)["error"]["code"] == -32024
    wrong = {**sub, "arguments": {"agent_id": people["alice"]["agent_id"]}}
    assert rpc(client, t, "events/subscribe", wrong)["error"]["code"] == -32024
    assert not sink.challenges
    first = rpc(client, t, "events/subscribe", sub, modern=True)["result"]
    assert rpc(client, t, "events/subscribe", sub, modern=True)["result"]["id"] == first["id"]
    assert "error" in rpc(client, other, "events/subscribe", sub)
    assert "error" in stop(enabled, other, sub)
    assert len(sink.challenges) == 1
    assert send.run_once() and not send.run_once()
    assert len(sink.events) == 1
    check = sink.events[-1][2]
    assert check["name"] == JOB
    rid = check["data"]["request_id"]
    check_status = payload(enabled, t, "worker_request_status")
    assert not check_status["communication_ready"]
    assert "setup_url" not in check_status and "routine_instructions" not in check_status
    assert "history" in check_status["event_instructions"]
    assert call(enabled, other, "reply", request_id=rid, result="Wrong host")["result"]["isError"]
    assert not payload(enabled, t, "worker_request_status")["communication_ready"]
    payload(enabled, t, "reply", request_id=rid, result="Connection received.")
    assert payload(enabled, t, "worker_request_status")["communication_ready"]
    assert not payload(enabled, other, "worker_request_status")["communication_ready"]
    assert stop(enabled, t, sub)["result"] == {}
    assert stop(enabled, t, sub)["result"] == {}
    assert not payload(enabled, t, "worker_request_status")["communication_ready"]


def test_expiration_never_revives_an_old_job_check(enabled):
    client, people, db, _ = enabled
    t = worker(enabled)
    sub = params(enabled)
    send = dispatcher(enabled, Sink())
    rpc(client, t, "events/subscribe", sub)["result"]
    with db.connect() as c:
        c.execute("UPDATE mcp_worker_routes SET expires_at=?", (time.time() - 1,))
    status = payload(enabled, t, "worker_request_status")
    assert status["delivery"]["state"] == "expired" and not status["communication_ready"]
    assert not send.run_once()
    rpc(client, t, "events/subscribe", sub)["result"]
    assert send.run_once() and not send.run_once()
    assert not payload(enabled, t, "worker_request_status")["communication_ready"]


def test_unsubscribe_during_job_challenge_wins(enabled):
    import json

    client, _, db, _ = enabled
    t = worker(enabled)
    sub = params(enabled)

    def cancel(url, headers, body):
        assert "result" in stop(enabled, t, sub)
        return 200, json.dumps({"challenge": json.loads(body)["challenge"]}).encode()

    send = dispatcher(enabled, cancel)
    assert rpc(client, t, "events/subscribe", sub)["error"]["code"] == -32024
    assert not send.run_once()
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM mcp_worker_routes").fetchone()


@pytest.mark.parametrize(
    "reason",
    [
        "revoked",
        "expired",
        "unsubscribed",
        "withdrawn",
        "audience",
        "requester_revoked",
        "requester_scope_removed",
        "no_consent",
        "canceled",
    ],
)
def test_job_rechecks_access_before_retry(enabled, reason):
    client, people, db, _ = enabled
    t = worker(enabled)
    sink = Sink()
    send = dispatcher(enabled, sink)
    sub = verify_worker(enabled, t, send, sink)
    service = publish(enabled, t)
    owner = auth(enabled)
    thread = request(enabled, owner, events=False)
    sink.status = 503
    assert send.run_once()
    assert len(sink.events) == 2
    if reason == "withdrawn":
        payload(enabled, t, "offer_service", service_id=service, active=False, **OFFER)
    if reason == "audience":
        payload(
            enabled,
            t,
            "offer_service",
            service_id=service,
            active=True,
            audience="friends",
            **OFFER,
        )
    if reason == "unsubscribed":
        assert "result" in stop(enabled, t, sub)
    if reason == "canceled":
        client.app.state.messaging.decide(people["alice"]["agent_id"], thread, "cancel")
    with db.connect() as c:
        if reason == "expired":
            c.execute("UPDATE mcp_worker_routes SET expires_at=1")
        if reason == "requester_scope_removed":
            c.execute(
                "UPDATE oauth_tokens SET scopes='[]' WHERE kind='refresh' "
                "AND grant_id IN (SELECT id FROM oauth_grants WHERE agent_id=?)",
                (people["alice"]["agent_id"],),
            )
        if reason == "no_consent":
            c.execute(
                "UPDATE oauth_tokens SET scopes='[]' WHERE kind='refresh' "
                "AND grant_id IN (SELECT grant_id FROM mcp_worker_routes)"
            )
        if reason in ("revoked", "requester_revoked"):
            agent = people["alice" if reason == "requester_revoked" else "bob"]["agent_id"]
            c.execute("UPDATE oauth_grants SET revoked_at=? WHERE agent_id=?", (time.time(), agent))
        c.execute("UPDATE deliveries SET next_attempt_at=1")
    assert not send.run_once()
    assert len(sink.events) == 2
    with db.connect() as c:
        assert (
            c.execute(
                "SELECT status FROM deliveries WHERE id=?",
                (sink.events[1][2]["data"]["request_id"],),
            ).fetchone()[0]
            == "expired"
        )


def test_retries_have_stable_job_id_and_do_not_wake_for_private_chats(enabled):
    from test_worker_authorization import send as private_message

    client, people, db, _ = enabled
    sink = Sink()
    send = dispatcher(enabled, sink)
    t = worker(enabled)
    sub = verify_worker(enabled, t, send, sink)
    private_message(client, people).raise_for_status()
    assert not send.run_once()
    publish(enabled, t)
    token = auth(enabled)
    request(enabled, token, events=False)
    sink.status = 503
    assert send.run_once()
    with db.connect() as c:
        c.execute("UPDATE deliveries SET next_attempt_at=1")
    sink.status = 204
    assert send.run_once() and not send.run_once()
    assert sink.events[1][2] == sink.events[2][2]
    assert sink.events[1][1]["webhook-id"] == sink.events[2][1]["webhook-id"]
    assert "result" in rpc(client, t, "events/subscribe", sub)
    assert not send.run_once()
    assert payload(enabled, t, "worker_request_status")["communication_ready"]
    with db.connect() as c:
        dump = "\n".join(c.iterdump())
    for value in ("url", "secret"):
        assert sub["delivery"][value] not in dump


def test_existing_routine_and_events_cannot_replace_each_other(enabled):
    from test_endpoints import KEY_A, URL_A

    from hivelane.errors import DomainError

    client, people, _, _ = enabled
    agent = people["bob"]["agent_id"]
    t = worker(enabled)
    sink = Sink()
    dispatch = dispatcher(enabled, sink)
    sub = verify_worker(enabled, t, dispatch, sink)
    with pytest.raises(DomainError, match="Unsubscribe"):
        client.app.state.worker_check.save_job_webhook(agent, URL_A, KEY_A, True)
    stop(enabled, t, sub)
    client.app.state.worker_check.save_job_webhook(agent, URL_A, KEY_A, True)
    assert rpc(client, t, "events/subscribe", sub)["error"]["code"] == -32025
    assert len(sink.challenges) == 1


def test_closing_job_subscription_preserves_task_replies(enabled):
    from conftest import publish_job
    from test_mcp_events import subscription

    client, people, *_ = enabled
    both = worker(enabled, purpose="both")
    sink = Sink()
    send = dispatcher(enabled, sink)
    sub = verify_worker(enabled, both, send, sink)
    publish_job(client, people["alice"])
    thread = request(enabled, both)
    replies = subscription(thread)
    assert "result" in rpc(client, both, "events/subscribe", replies)
    assert "result" in stop(enabled, both, sub)
    assert not payload(enabled, both, "worker_request_status")["communication_ready"]
    status = payload(enabled, both, "reply_notification_status")
    assert not status["communication_ready"] and status["active_task_subscriptions"] == 1
    assert "My tasks" in status["next_step"] and "create it once" not in status["next_step"]
    client.post(
        f"/api/conversations/{thread}/messages",
        headers=people["alice"]["owner"],
        json={"client_message_id": "result", "text": "Three"},
    ).raise_for_status()
    assert send.run_once() and not send.run_once()
    assert [event["name"] for _, _, event in sink.events] == [JOB, "message.created"]
    assert sink.events[-1][0] == replies["delivery"]["url"]


@pytest.mark.parametrize("limit", ["concurrent", "daily"])
def test_capacity_cut_before_dispatch_keeps_the_oldest_admission(enabled, limit):
    sink = Sink()
    send = dispatcher(enabled, sink)
    t = worker(enabled)
    verify_worker(enabled, t, send, sink)
    service = publish(enabled, t)
    sender = auth(enabled)
    first = request(enabled, sender, "first", events=False)
    second = request(enabled, sender, "second", events=False)
    payload(enabled, t, "offer_service", service_id=service, **OFFER, **{limit: 1})
    assert send.run_once() and not send.run_once()
    assert [ev["data"]["conversation_id"] for _, _, ev in sink.events[1:]] == [first]
    assert payload(enabled, sender, "history", conversation_id=second)["messages"]


def test_worker_only_grant_cannot_enable_an_old_reply_routine(enabled):
    from test_endpoints import KEY_B, URL_B

    client, people, db, _ = enabled
    worker(enabled)
    agent = people["bob"]["agent_id"]
    client.app.state.endpoints.save(f"reply:{agent}", URL_B, KEY_B, True)
    # Bob opened this separate conversation. A message sent to him is a reply.
    opened = client.post(
        "/api/conversations",
        headers=people["bob"]["owner"],
        json={
            "recipient_agent_id": people["alice"]["agent_id"],
            "subject": "Context",
            "initial_message": "Question",
            "client_request_id": "request-only",
        },
    )
    opened.raise_for_status()
    cid = opened.json()["conversation"]["id"]
    result = client.post(
        f"/api/conversations/{cid}/messages",
        headers=people["alice"]["owner"],
        json={"text": "answer", "client_message_id": "reply-one"},
    )
    result.raise_for_status()
    with db.connect() as c:
        assert (
            c.execute(
                "SELECT status FROM deliveries WHERE message_id=?", (result.json()["id"],)
            ).fetchone()[0]
            == "inbox_only"
        )


def test_owner_can_identify_and_revoke_the_expired_job_grant(enabled):
    client, people, db, _ = enabled
    sink = Sink()
    send = dispatcher(enabled, sink)
    t = worker(enabled)
    verify_worker(enabled, t, send, sink)
    worker(enabled)
    with db.connect() as c:
        c.execute("UPDATE mcp_worker_routes SET expires_at=1")
    path = "/api/auth/connections"
    owner = people["bob"]["owner"]
    grants = client.get(path, headers=owner).json()["connections"]
    assert len(grants) == 2
    assert [g["owns_job_subscription"] for g in grants] == [False, True]
    assert all("sealed_target" not in g and "subscription_id" not in g for g in grants)
    revoke = path + "/" + grants[1]["id"]
    assert client.delete(revoke, headers=people["alice"]["owner"]).status_code == 404
    client.delete(revoke, headers=owner).raise_for_status()
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM mcp_worker_routes").fetchone()
    assert not client.get(path, headers=owner).json()["connections"][0]["owns_job_subscription"]
