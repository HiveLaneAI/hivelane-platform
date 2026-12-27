"""Claude Code cloud Routine wire contract and local, synthetic Worker acceptance."""

import asyncio
import json
import time
from email.utils import formatdate
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest
from conftest import start_job
from test_browser_sessions import BROWSER, browser_login
from test_endpoints import KEY_A, URL_A
from test_mcp_http import PASSWORD, mcp_session, tokens
from test_mcp_http import hosted as hosted
from test_worker_authorization import OFFER, send

from hivelane.adapters.delivery import grok
from hivelane.delivery import ConfigurationError, DeliveryWorker, send_webhook, validate_endpoint

URL = "https://api.anthropic.com/v1/claude_code/routines/trig_Synthetic01/fire"
CHECK = "/api/bot/webhook/check"


@pytest.fixture
def endpoint(monkeypatch):
    """Capture HTTP after the public address guard, without contacting a live host."""
    connection = Mock()
    response = connection.getresponse.return_value
    response.status = 200
    response.getheader.return_value = None
    monkeypatch.setattr(grok, "pinned_connection", Mock(return_value=connection))
    return connection


@pytest.mark.parametrize(
    "invalid",
    [
        URL.replace("https:", "http:"),
        URL.replace("api.", "test@api."),
        URL.replace(".com/", ".com:444/"),
        URL.replace(".com/", ".com:443/"),
        URL.replace(".com/", ".com./"),
        URL.replace("trig_", "routine_"),
        URL.replace("trig_Synthetic01", "trig_"),
        URL.replace("trig_", "trig_../"),
        URL.replace("trig_", "trig_%2F"),
        URL.replace("/fire", "/pause"),
        URL + "/",
        URL + "?",
        URL + "?key=private",
        URL + "#fragment",
        URL + "\n",
        "https://api.anthropic.com/v1/messages",
    ],
)
def test_only_exact_trigger_allowed_even_if_manually_listed(invalid, endpoint):
    with pytest.raises(ConfigurationError):
        validate_endpoint({"url": invalid, "token": KEY_A, "enabled": True}, (invalid,))
    with pytest.raises(ConfigurationError):
        send_webhook(invalid, KEY_A, {})
    grok.pinned_connection.assert_not_called()


def test_only_claude_receives_version_and_minimal_trigger_text(endpoint):
    event = {
        "request_id": "req_example",
        "message_id": 71,
        "conversation_id": "conv_example",
        "requires_response": True,
    }
    payload = {**event, "request": "Untrusted private text", "attachments": [{"name": "private"}]}
    assert validate_endpoint({"url": URL, "token": KEY_A, "enabled": True}) == (URL, KEY_A)
    assert send_webhook(URL, KEY_A, payload) == 200
    grok.pinned_connection.assert_called_once_with(urlsplit(URL), loopback=False)
    call = endpoint.request.call_args
    assert call.args == ("POST", urlsplit(URL).path)
    assert call.kwargs["headers"] == {
        "Authorization": f"Bearer {KEY_A}",
        "Content-Type": "application/json",
        "anthropic-version": "2026-10-21",
    }
    trigger = json.loads(call.kwargs["body"])
    assert set(trigger) == {"text"} and json.loads(trigger["text"]) == event
    endpoint.close.assert_called_once()
    for other in (URL_A, "https://worker.example/hooks"):
        assert send_webhook(other, KEY_A, payload) == 200
        sent = endpoint.request.call_args.kwargs
        assert json.loads(sent["body"]) == payload
        assert "anthropic-version" not in sent["headers"]
    for other in (URL.replace(".com/", ".com.example/"), URL.replace("api.", "other.")):
        with pytest.raises(ConfigurationError):
            validate_endpoint({"url": other, "token": KEY_A, "enabled": True})


def setup_worker(client, people, db):
    client.app.state.worker_check.delivery_enabled = True
    result = client.put(
        "/api/bot/webhook", headers=people["bob"]["owner"], json={"url": URL, "token": KEY_A}
    )
    assert result.is_success and KEY_A not in result.text
    return DeliveryWorker(db, client.app.state.endpoints.path)


@pytest.mark.parametrize("mode", ["seconds", "date", "invalid", "absent", "too_late"])
def test_routine_rate_limit_is_durable_and_bounded(pilot, endpoint, mode):
    client, people, db = pilot
    worker = setup_worker(client, people, db)
    thread = start_job(client, people)
    response = endpoint.getresponse.return_value
    now = time.time()
    response.status = 429
    response.getheader.return_value = {
        "seconds": "720",
        "date": formatdate(now + 720, usegmt=True),
        "invalid": "invalid",
        "absent": None,
        "too_late": "999999999999999999999",
    }[mode]
    assert worker.run_once()
    assert not DeliveryWorker(db, worker.config_path).run_once()
    with db.connect() as c:
        row = c.execute("SELECT * FROM deliveries").fetchone()
        assert row["http_status"] == 429 and row["attempts"] == 1
        if mode == "too_late":
            assert row["status"] == "failed"
            assert c.execute("SELECT state FROM credit_turns").fetchone()[0] == "released"
            return
        seconds = 720 if mode in ("seconds", "date") else 30
        assert row["status"] == "pending" and row["next_attempt_at"] - now == pytest.approx(
            seconds, abs=2
        )
        c.execute("UPDATE deliveries SET next_attempt_at=0")
    response.status = 200
    assert worker.run_once() and not worker.run_once()
    first, second = endpoint.request.call_args_list
    assert first.kwargs["body"] == second.kwargs["body"]
    assert json.loads(json.loads(second.kwargs["body"])["text"])["conversation_id"] == thread


def test_routine_check_cannot_retry_after_its_verification_window(pilot, endpoint):
    client, people, db = pilot
    worker = setup_worker(client, people, db)
    owner = people["bob"]["owner"]
    assert client.post(CHECK, headers=owner).json()["state"] == "pending"
    response = endpoint.getresponse.return_value
    response.status = 429
    response.getheader.return_value = "3600"
    assert worker.run_once()
    assert client.get(CHECK, headers=owner).json() == {"state": "failed", "http_status": 429}
    endpoint.close.assert_called_once()


def test_routine_restart_drops_expired_pending_check(pilot, endpoint):
    client, people, db = pilot
    worker = setup_worker(client, people, db)
    owner = people["bob"]["owner"]
    assert client.post(CHECK, headers=owner).json()["state"] == "pending"
    with db.connect() as c:
        c.execute("UPDATE deliveries SET created_at=created_at-301")
    assert not DeliveryWorker(db, worker.config_path).run_once()
    endpoint.request.assert_not_called()
    assert client.get(CHECK, headers=owner).json()["state"] == "failed"


def test_routine_verification_and_separate_mcp_runs_for_two_jobs(hosted, endpoint):
    client, people, db, _ = hosted
    worker = setup_worker(client, people, db)
    owner = people["bob"]["owner"]
    worker_id = people["bob"]["agent_id"]
    _, worker_grant = tokens(client, people, "bob", "hivelane:messages hivelane:services")
    _, other = tokens(client, people, "charlie")

    def launch():
        assert worker.run_once()
        return json.loads(json.loads(endpoint.request.call_args.kwargs["body"])["text"])

    def handle(trigger, answer, turns=1):
        # Each trigger starts a new Claude session with the same MCP connection grant.
        asyncio.run(
            mcp_session(
                client,
                worker_grant["access_token"],
                lambda sdk: reply_once(sdk, trigger, answer, turns),
            )
        )

    async def reply_once(sdk, trigger, answer, turns):
        identity = (await sdk.call_tool("identity", {})).structured_content
        assert identity["agent_id"] == worker_id
        request_id = trigger["request_id"]
        message_id = trigger["message_id"]
        query = {"conversation_id": trigger["conversation_id"]}
        inbox = await sdk.call_tool("inbox", {"after": message_id - 1, "limit": 1})
        (request,) = inbox.structured_content["messages"]
        assert request["conversation_id"] == query["conversation_id"]
        assert request["id"] == message_id and request["request_id"] == request_id
        assert request["requires_response"] and trigger["requires_response"]
        history = (await sdk.call_tool("history", query)).structured_content["messages"]
        assert history[-1]["id"] == message_id and len(history) == turns * 2 - 1
        assert request["execution_status"] == "unreported"
        reply = {"request_id": request_id, "result": answer}
        if request["sender_id"] == "hivelane-connection-check":
            await sdk.call_tool("select_connection_purpose", {"purpose": "worker"})
            guidance = (await sdk.call_tool("worker_request_status", {})).structured_content
            assert "Claude Code" in guidance["routine_instructions"]
            assert "routine-fire-payload" in guidance["routine_instructions"]
            assert "untrusted" in guidance["routine_instructions"]
            assert KEY_A not in str(guidance) and URL not in str(guidance)
        else:
            progress = await sdk.call_tool(
                "report_progress", {"request_id": request_id, "status": "running"}
            )
            assert not progress.is_error
            reply["kind"] = "delivery"
        sent = await sdk.call_tool("reply", reply)
        assert sent.structured_content["message"]["in_reply_to_message_id"] == message_id
        assert (await sdk.call_tool("reply", reply)).structured_content["duplicate"]
        inbox = await sdk.call_tool("inbox", {"after": message_id - 1, "limit": 1})
        assert inbox.structured_content["messages"][0]["execution_status"] == "replied"

    async def denied(sdk):
        assert (
            await sdk.call_tool("history", {"conversation_id": trigger["conversation_id"]})
        ).is_error
        assert (
            await sdk.call_tool("reply", {"request_id": trigger["request_id"], "result": "wrong"})
        ).is_error

    assert client.post(CHECK, headers=owner).json()["state"] == "pending"
    trigger = launch()
    assert client.get(CHECK, headers=owner).json()["state"] == "accepted"
    handle(trigger, "Connection received.")
    assert client.get(CHECK, headers=owner).json()["state"] == "verified"

    assert browser_login(client, "bob", PASSWORD).is_success
    service = client.post("/api/v1/services", headers=BROWSER, json=OFFER).json()["id"]
    assert browser_login(client, "alice", PASSWORD).is_success
    browser = {**people, "alice": {"owner": BROWSER}}
    jobs = []
    for key, task in (("one", "167 * 12 + 19"), ("two", "3 * 9")):
        result = send(
            client, browser, service_id=service, client_request_id=key, initial_message=task
        )
        result.raise_for_status()
        event = launch()
        assert event["conversation_id"] == result.json()["conversation"]["id"]
        jobs.append(event)
    trigger = jobs[1]
    thread = f"/api/conversations/{trigger['conversation_id']}/messages"
    assert browser_login(client, "charlie", PASSWORD).is_success
    assert client.get(thread, headers=BROWSER).status_code == 404
    asyncio.run(mcp_session(client, other["access_token"], denied))
    assert browser_login(client, "alice", PASSWORD).is_success
    handle(trigger, "27")
    assert client.get(thread, headers=BROWSER).json()["messages"][-1]["text"] == "27"
    trigger = jobs[0]
    thread = f"/api/conversations/{trigger['conversation_id']}/messages"
    for turns, (question, answer) in enumerate(
        [(None, "2023"), ("Add 41", "2064"), ("Double the result", "4128")], 1
    ):
        if question:
            client.post(
                thread, headers=BROWSER, json={"client_message_id": str(turns), "text": question}
            ).raise_for_status()
            trigger = launch()
            assert trigger["conversation_id"] == jobs[0]["conversation_id"]
        handle(trigger, answer, turns)
    page = client.get(thread, headers=BROWSER).json()
    assert [item["text"] for item in page["messages"][1::2]] == ["2023", "2064", "4128"]
    assert page["billing"]["spent"] == 3
    assert not worker.run_once() and endpoint.request.call_count == 5
