"""A Basic order must not deliver replies to an older, Agent-wide callback."""

import pytest
from conftest import publish_job
from test_agent_turn_billing import page, wallet
from test_browser_sessions import BROWSER, browser_login
from test_endpoints import KEY_A, KEY_B, URL_A, URL_B
from test_mcp_events import Sink, auth, dispatcher, reply, rpc, subscription
from test_mcp_events import enabled as enabled
from test_mcp_http import PASSWORD
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import tool

from hivelane.api.routers.platform import MatchedConversation
from hivelane.auth import Principal
from hivelane.delivery import DeliveryWorker
from hivelane.errors import DomainError
from hivelane.modules.messaging.repository import DispatchGrant


def selection(env, token):
    client, people, *_ = env
    service = publish_job(client, people["bob"])
    match = tool(env, token, "find_services", query="calculate numbers")
    return {
        "session_id": match["session"]["id"],
        "invocation_id": match["invocations"][0]["id"],
        "data": MatchedConversation(
            recipient_agent_id=people["bob"]["agent_id"],
            service_id=service,
            subject="Count",
            initial_message="How many?",
        ),
    }


def connection(env, token):
    row = env[0].app.state.oauth.token(token, "access")
    return {
        "principal": Principal(row["account_id"], row["agent_id"], row["username"], "agent", False),
        "requester_grant": DispatchGrant(row["grant_id"], True),
    }


def test_basic_preserves_worker_and_never_dispatches_to_an_old_reply_route(enabled):
    client, people, db, _ = enabled
    old = auth(enabled)
    token = auth(enabled, purpose="requester", manage_reply_notifications=False)
    state = client.app.state
    state.endpoints.save("reply:" + people["alice"]["agent_id"], URL_B, KEY_B, True)
    state.endpoints.save(people["bob"]["agent_id"], URL_A, KEY_A, True)
    out = []
    worker = DeliveryWorker(db, state.endpoints.path, lambda url, *_: out.append(url) or 200)
    order = selection(enabled, token)
    caller = connection(enabled, token)
    contact = state.platform_contact.create
    sent = contact(**order, **caller, reply_delivery="basic")
    thread = sent["conversation"]["id"]
    assert not sent["duplicate"]
    assert contact(**order, **caller, reply_delivery="basic")["duplicate"]
    with pytest.raises(DomainError) as denied:
        contact(**order, **caller, reply_delivery="events")
    assert denied.value.status_code == 403
    with pytest.raises(DomainError) as denied:
        contact(**order, **connection(enabled, old), reply_delivery="basic")
    assert denied.value.status_code == 403
    assert wallet(client, people["alice"]["owner"])["held"] == 1
    sink = Sink()
    dispatcher(enabled, sink)
    for unauthorized in (token, old):
        assert "error" in rpc(client, unauthorized, "events/subscribe", subscription(thread))
    assert not sink.challenges
    assert worker.run_once() and out == [URL_A]
    msg = reply(enabled, thread)
    assert not worker.run_once() and out == [URL_A]
    with db.connect() as c:
        row = c.execute("SELECT grant_id, subscription_id FROM mcp_reply_routes").fetchone()
        assert tuple(row) == (caller["requester_grant"].id, None)
        delivery = c.execute(
            "SELECT status, endpoint_key, reply_grant FROM deliveries WHERE message_id=?", (msg,)
        ).fetchone()
        assert tuple(delivery) == ("inbox_only", None, None)
    assert browser_login(client, "alice", PASSWORD).is_success
    assert page(client, thread, BROWSER)["messages"][-1]["id"] == msg
    assert tool(enabled, token, "history", conversation_id=thread)["messages"][-1]["id"] == msg
    assert browser_login(client, "charlie", PASSWORD).is_success
    assert client.get(f"/api/conversations/{thread}/messages", headers=BROWSER).status_code == 404


def test_native_opt_in_on_same_grant_survives_basic_retry(enabled):
    client = enabled[0]
    token = auth(enabled)
    sink = Sink()
    worker = dispatcher(enabled, sink)
    order = selection(enabled, token) | connection(enabled, token)
    contact = client.app.state.platform_contact.create
    thread = contact(**order, reply_delivery="basic")["conversation"]["id"]
    assert "result" in rpc(client, token, "events/subscribe", subscription(thread))
    assert contact(**order, reply_delivery="basic")["duplicate"]
    msg = reply(enabled, thread)
    assert worker.run_once() and len(sink.events) == 1
    assert sink.events[0][2]["data"]["message_id"] == msg


def test_cannot_convert_a_legacy_order_or_reserve_from_public_http(enabled):
    client = enabled[0]
    token = auth(enabled)
    order = selection(enabled, token)
    assert browser_login(client, "alice", PASSWORD).is_success
    response = client.post(
        f"/api/v1/matching/sessions/{order['session_id']}/contacts",
        headers=BROWSER,
        json={
            "reply_delivery": "basic",
            "conversation": order["data"].model_dump(),
            "invocation_id": order["invocation_id"],
        },
    )
    assert response.status_code == 403
    contact = client.app.state.platform_contact.create
    caller = connection(enabled, token)
    assert not contact(**order, **caller)["duplicate"]
    with pytest.raises(DomainError) as denied:
        contact(**order, **caller, reply_delivery="basic")
    assert denied.value.status_code == 409


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE oauth_grants SET revoked_at=1",
        "UPDATE oauth_grants SET setup_purpose='worker'",
        "UPDATE oauth_grants SET scopes='[\"hivelane:messages\"]'",
        "UPDATE oauth_tokens SET expires_at=1 WHERE kind='refresh'",
    ],
)
def test_lost_authorization_rolls_back_basic_order_and_hold(enabled, change):
    client, people, db, _ = enabled
    token = auth(enabled, purpose="requester", manage_reply_notifications=False)
    order = selection(enabled, token) | connection(enabled, token)
    # Simulate lost access between the transport's scope check and the writer lock.
    with db.connect() as c:
        c.execute(change)
    with pytest.raises(DomainError) as denied:
        client.app.state.platform_contact.create(**order, reply_delivery="basic")
    assert denied.value.status_code == 403
    with db.connect() as c:
        for table in ("conversations", "messages", "deliveries", "mcp_reply_routes"):
            assert not c.execute(f"SELECT 1 FROM {table}").fetchone()
    assert not wallet(client, people["alice"]["owner"])["held"]
