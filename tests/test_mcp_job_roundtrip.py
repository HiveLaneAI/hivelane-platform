"""OAuth hosts receive signed job and reply events, then fetch task context over MCP."""

import base64
import hmac
import json
import time

from events_https import loopback_https
from test_browser_sessions import BROWSER, browser_login
from test_event_webhook import signature
from test_mcp_events import EVENT, Sink, auth, dispatcher, request, rpc, subscription
from test_mcp_events import enabled as enabled
from test_mcp_http import PASSWORD
from test_mcp_http import hosted as hosted

JOB = "job.requested"
OFFER = {"name": "Calculation", "description": "Calculate numbers", "tags": ["math"]}


def raw_tool(env, token, operation, **arguments):
    return rpc(env[0], token, "tools/call", {"name": operation, "arguments": arguments})


def tool(env, token, operation, **arguments):
    result = raw_tool(env, token, operation, **arguments)["result"]
    assert not result.get("isError"), operation
    return result["structuredContent"]


def worker_auth(env, username="bob", *, purpose="worker", setup=True, identify=True):
    both = purpose == "both"
    scope = "hivelane:messages hivelane:services hivelane:worker-setup"
    token = auth(
        env,
        username,
        scope="hivelane:discover " + scope if both else scope,
        purpose=purpose,
        manage_worker_notifications=setup,
        manage_reply_notifications=both,
    )
    if identify:
        identity = tool(env, token, "identity")
        assert identity["agent_id"] == env[1][username]["agent_id"]
        assert identity["setup_purpose"] == purpose
    return token


def job_subscription(env, username="bob"):
    agent_id = env[1][username]["agent_id"]
    return subscription("jobs-" + agent_id) | {"name": JOB, "arguments": {"agent_id": agent_id}}


def verify_worker(env, token, dispatcher, sink, params=None, *, modern=True):
    params = params or job_subscription(env)
    result = rpc(env[0], token, "events/subscribe", params, modern=modern)
    assert "result" in result, result["error"]["code"]
    assert not tool(env, token, "worker_request_status")["communication_ready"]
    assert dispatcher.run_once()
    url, headers, probe = sink.events[-1]
    assert url == params["delivery"]["url"]
    assert headers["X-MCP-Subscription-Id"] == result["result"]["id"]
    assert probe["name"] == JOB
    assert not tool(env, token, "worker_request_status")["communication_ready"]
    # A valid challenge and an HTTP 202 do not prove the Worker can read and answer.
    assert raw_tool(env, token, "offer_service", **OFFER)["result"]["isError"]
    thread = probe["data"]["conversation_id"]
    (message,) = tool(env, token, "history", conversation_id=thread)["messages"]
    assert message["id"] == probe["data"]["message_id"] and message["requires_response"]
    request_id = probe["data"]["request_id"]
    assert tool(env, token, "reply", request_id=request_id, result="Connection received.")[
        "received"
    ]
    status = tool(env, token, "worker_request_status")
    assert status["communication_ready"] and status["delivery"]["state"] == "verified"
    return params


def publish(env, token):
    draft = tool(env, token, "offer_service", active=False, **OFFER)
    published = tool(env, token, "offer_service", active=True, service_id=draft["id"], **OFFER)
    assert published["active"] and published["id"] == draft["id"]
    return published["id"]


class SignedSink(Sink):
    """Authenticate callbacks with the independent key assigned to each HTTPS path."""

    def __init__(self):
        super().__init__()
        self.keys = {}
        self.seen = set()

    def register(self, params):
        delivery = params["delivery"]
        self.keys[delivery["url"]] = base64.b64decode(delivery["secret"].removeprefix("whsec_"))

    def __call__(self, url, headers, body):
        # Keep signing material out of assertion introspection. Reject stale or
        # duplicated callbacks before the simulated host reads any task.
        if abs(time.time() - int(headers["webhook-timestamp"])) >= 300:
            return 401, b""
        if not hmac.compare_digest(
            headers["webhook-signature"], signature(headers, body, self.keys[url])
        ):
            return 401, b""
        marker = (headers["X-MCP-Subscription-Id"], headers["webhook-id"])
        if marker in self.seen:
            return 204, b""
        self.seen.add(marker)
        event = json.loads(body)
        if event.get("type") == "verification":
            assert set(event) == {"type", "challenge"}
        else:
            assert set(event) == {"eventId", "name", "timestamp", "cursor", "data"}
            assert set(event["data"]) == {"conversation_id", "message_id", "request_id"}
        return super().__call__(url, headers, body)


def dashboard(env, username):
    client, people, *_ = env
    browser_login(client, username, PASSWORD).raise_for_status()
    agents = client.get("/api/v1/identity/agents", headers=BROWSER).json()["agents"]
    return next(agent for agent in agents if agent["id"] == people[username]["agent_id"])


def test_signed_jobs_and_replies_three_rounds(enabled, tmp_path, monkeypatch):
    client, people, *_ = enabled
    worker = worker_auth(enabled)
    jobs = job_subscription(enabled)
    sink = SignedSink()
    sink.register(jobs)
    dispatch = dispatcher(enabled)
    descriptors = rpc(client, worker, "events/list", modern=True)["result"]["events"]
    assert [item["name"] for item in descriptors] == [JOB]
    assert descriptors[0]["inputSchema"]["required"] == ["agent_id"]
    with loopback_https(tmp_path, monkeypatch, sink):
        verify_worker(enabled, worker, dispatch, sink, jobs)
        jobs_id = sink.events[-1][1]["X-MCP-Subscription-Id"]
        service_id = publish(enabled, worker)
        requester = auth(enabled)
        assert tool(enabled, requester, "identity")["agent_id"] == people["alice"]["agent_id"]
        # The SDK performs discovery and contacts the recommended service.
        thread = request(enabled, requester)
        replies = subscription(thread)
        sink.register(replies)
        reply_id = rpc(client, requester, "events/subscribe", replies, modern=True)["result"]["id"]
        assert reply_id != jobs_id
        assert (
            dashboard(enabled, "alice")["delivery_channels"]["requester"][
                "active_task_subscriptions"
            ]
            == 1
        )
        assert dashboard(enabled, "bob")["delivery_channels"]["worker"]["mode"] == "events"
        assert (
            tool(enabled, requester, "conversations")["conversations"][0]["service_id"]
            == service_id
        )

        def receive(params, sub_id):
            before = len(sink.events)
            assert dispatch.run_once()
            assert len(sink.events) == before + 1
            url, headers, event = sink.events[-1]
            assert url == params["delivery"]["url"]
            assert headers["X-MCP-Subscription-Id"] == sub_id
            assert event["name"] == params["name"]
            assert event["data"]["conversation_id"] == thread
            return event["data"]

        transcript = []
        for i, (question, answer) in enumerate(
            [("One plus two", "3"), ("Now add 29", "32"), ("Double that", "64")]
        ):
            if i:
                follow = dict(conversation_id=thread, text=question, client_message_id=f"turn-{i}")
                tool(enabled, requester, "send_message", **follow)
                assert tool(enabled, requester, "send_message", **follow)["duplicate"]

            job = receive(jobs, jobs_id)
            transcript.append(question)
            context = tool(enabled, worker, "history", conversation_id=thread)["messages"]
            assert [row["text"] for row in context] == transcript
            assert context[-1]["id"] == job["message_id"] and context[-1]["requires_response"]
            tool(enabled, worker, "report_progress", request_id=job["request_id"], status="running")
            reply = {"request_id": job["request_id"], "result": answer}
            result = tool(enabled, worker, "reply", **reply)
            assert result["received"] and not result["duplicate"]
            assert tool(enabled, worker, "reply", **reply)["duplicate"]

            notice = receive(replies, reply_id)
            transcript.append(answer)
            history = tool(enabled, requester, "history", conversation_id=thread)["messages"]
            assert [row["text"] for row in history] == transcript
            assert history[-1]["in_reply_to_message_id"] == job["message_id"]
            assert history[-1]["id"] == notice["message_id"] == result["message"]["id"]
            assert not history[-1]["requires_response"]
            # A task result can start a follow-up, never an automatic reply loop.
            loop = raw_tool(
                enabled, requester, "reply", request_id=notice["request_id"], result="Thanks"
            )
            assert loop["result"]["isError"]
            deliveries = tool(enabled, requester, "delivery_status", conversation_id=thread)
            sent, received = deliveries["deliveries"][-2:]
            assert sent["id"] == job["request_id"] and sent["status"] == "replied"
            assert sent["reply_message_id"] == notice["message_id"]
            assert received["id"] == notice["request_id"] and received["status"] == "accepted"
            assert not dispatch.run_once()

        assert len(sink.challenges) == 2
        assert [e["name"] for _, _, e in sink.events] == [JOB] + [JOB, EVENT] * 3
        assert len({event["eventId"] for _, _, event in sink.events}) == 7


def test_web_request_and_job_delivery_permissions(enabled):
    client, people, *_ = enabled
    worker = worker_auth(enabled)
    outsider = auth(enabled, "charlie")
    sink = Sink()
    dispatch = dispatcher(enabled, sink)
    agent = people["bob"]["agent_id"]
    selected = {**BROWSER, "X-Hivelane-Actor": agent}
    before = dashboard(enabled, "bob")
    assert not before["worker_verified"]
    services = "/api/v1/services"
    assert client.post(services, headers=selected, json=OFFER).status_code == 409
    verify_worker(enabled, worker, dispatch, sink, modern=False)
    after = dashboard(enabled, "bob")
    assert after["worker_verified"] and not after["requester_verified"]
    assert after["delivery_channels"]["worker"]["state"] == "verified"
    created = client.post(services, headers=selected, json=OFFER | {"acceptance": "manual"})
    created.raise_for_status()
    browser_login(client, "alice", PASSWORD).raise_for_status()
    personal = {**BROWSER, "X-Hivelane-Actor": "personal"}
    request_body = {
        "recipient_agent_id": agent,
        "service_id": created.json()["id"],
        "subject": "Inventory",
        "initial_message": "Count 6 crates of 12",
        "client_request_id": "web-order",
    }
    opened = client.post("/api/conversations", headers=personal, json=request_body)
    opened.raise_for_status()
    thread = opened.json()["conversation"]["id"]
    path = f"/api/conversations/{thread}"
    assert not dispatch.run_once()
    assert raw_tool(enabled, worker, "history", conversation_id=thread)["result"]["isError"]

    browser_login(client, "bob", PASSWORD).raise_for_status()
    client.post(
        path + "/decision", headers=selected, json={"decision": "approve"}
    ).raise_for_status()
    assert dispatch.run_once()
    _, _, job = sink.events[-1]
    assert job["name"] == JOB and job["data"]["conversation_id"] == thread
    request_id = job["data"]["request_id"]
    records = client.get(path + "/messages", headers=selected).json()["messages"]
    assert records == tool(enabled, worker, "history", conversation_id=thread)["messages"]
    assert records[0]["id"] == job["data"]["message_id"]

    browser_login(client, "charlie", PASSWORD).raise_for_status()
    assert client.get(path + "/messages", headers=BROWSER).status_code == 404
    assert raw_tool(enabled, outsider, "history", conversation_id=thread)["result"]["isError"]
    assert raw_tool(enabled, outsider, "reply", request_id=request_id, result="X")["result"][
        "isError"
    ]
    assert tool(enabled, worker, "reply", request_id=request_id, result="72")["received"]
    browser_login(client, "alice", PASSWORD).raise_for_status()
    history = client.get(path + "/messages", headers=personal).json()["messages"]
    assert [item["text"] for item in history] == [request_body["initial_message"], "72"]
    assert history[-1]["in_reply_to_message_id"] == job["data"]["message_id"]
    assert not dispatch.run_once() and len(sink.events) == 2
