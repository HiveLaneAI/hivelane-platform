"""Exercise the first actions an OAuth host can take without a pre-existing Routine."""

from conftest import publish_job
from test_mcp_events import EVENT, Sink, auth, dispatcher, rpc, stop, subscription
from test_mcp_events import enabled as enabled
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import JOB, job_subscription, tool, worker_auth


def test_first_task_reserves_before_subscription(enabled, monkeypatch):
    client, people, db, _ = enabled
    publish_job(client, people["bob"])
    sink = Sink()
    dispatcher(enabled, sink)
    token = auth(enabled)
    identity = tool(enabled, token, "identity")
    status = tool(enabled, token, "reply_notification_status")
    assert not status["communication_ready"]
    assert status["active_task_subscriptions"] == 0
    tools = rpc(client, token, "tools/list", modern=True)["result"]["tools"]
    contact = next(t for t in tools if t["name"] == "contact")
    (event,) = rpc(client, token, "events/list", modern=True)["result"]["events"]
    match = tool(enabled, token, "find_services", query="calculate numbers", client_key="first")
    for text in (
        identity["next_step"],
        status["next_step"],
        contact["description"],
        event["description"],
        match["task_guidance"],
    ):
        assert text.index("contact") < text.index(EVENT)
        assert "reply_delivery" in text and "conversation.id" in text
        assert "Only after activation, read history once with wait_seconds=0" in text
        assert "After a gap, catch up once with wait_seconds=0" in text
        assert "wait_seconds=15" not in text
    assert "native Events tool" in contact["description"]
    assert "no prior" in contact["description"].lower()
    assert "omit reply_delivery" in contact["description"]
    assert "owner requests Basic" in contact["description"]
    assert "only if the owner requests automatic" not in contact["description"]
    assert "early linked replies before you end the turn" in contact["description"]
    assert "host can subscribe" in contact["description"]
    run = match["invocations"][-1]
    candidate = run["result"]["candidates"][0]
    arguments = dict(
        session_id=match["session"]["id"],
        invocation_id=run["id"],
        recipient_agent_id=candidate["agent_id"],
        service_id=candidate["service_id"],
        subject="One authorized task",
        initial_message="One plus two",
        client_request_id="same-first-request",
        reply_delivery="events",
    )
    sent = tool(enabled, token, "contact", **arguments)
    thread = sent["conversation"]["id"]
    expected = {"name": EVENT, "arguments": {"conversation_id": thread}}
    assert sent["event_subscription"] == expected
    assert sent["event_subscription_active"] is False
    pending = sent["task_guidance"]
    assert "not subscribed" in pending
    assert "native Events tool" in pending
    assert "message.created" in pending and "event_subscription.arguments" in pending
    assert pending.index("subscribe now") < pending.index("history")
    assert "does not activate" in pending
    assert "No polling" in pending
    assert "If denied, do not retry" in pending
    assert "Never resend" in pending
    assert "Do not promise" in pending
    assert "Only after activation, read history once with wait_seconds=0" in pending
    assert "On each new event, read history once with wait_seconds=0" in pending
    assert "wait_seconds=15" not in pending
    waiting = tool(enabled, token, "history", conversation_id=thread)
    assert not waiting["event_subscription_active"]
    guidance = waiting["task_guidance"]
    assert guidance.index("No polling") < guidance.index("wait_seconds=15")
    assert "does not activate" in guidance
    assert thread != arguments["session_id"]
    assert "history" in sent["task_guidance"]
    assert not sink.challenges
    with db.connect() as c:
        assert (
            c.execute(
                "SELECT COUNT(*) FROM mcp_reply_routes WHERE sealed_target IS NULL"
            ).fetchone()[0]
            == 1
        )
    params = subscription(thread) | sent["event_subscription"]
    assert "result" in rpc(client, token, "events/subscribe", params, modern=True)
    assert len(sink.challenges) == 1
    retried = tool(enabled, token, "contact", **arguments)
    assert retried["event_subscription"] == expected
    assert retried["event_subscription_active"] is True
    # Hosts may omit optional fields when retrying an acknowledged request.
    replay = {k: v for k, v in arguments.items() if k != "reply_delivery"}
    recovered = tool(enabled, token, "contact", **replay)
    assert recovered["duplicate"] and recovered["conversation"]["id"] == thread
    assert recovered["event_subscription_active"] is True
    assert recovered["event_subscription"] == expected
    assert len(sink.challenges) == 1

    # Nothing has arrived yet. The catch-up must not block on an empty page.
    async def unexpected_wait(seconds):
        raise AssertionError(f"Unexpected wait of {seconds} seconds during event catch-up")

    monkeypatch.setattr("hivelane.adapters.mcp.waiting.sleep", unexpected_wait)
    fresh = tool(
        enabled, token, "history", conversation_id=thread, after=sent["next_after"], wait_seconds=0
    )
    assert fresh["event_subscription_active"] is True and fresh["messages"] == []
    for subscribed in (retried, recovered, fresh):
        assert "native Events tool" not in subscribed["task_guidance"]
        assert "Never poll while subscribed" in subscribed["task_guidance"]
        assert (
            "On each new event, read history once with wait_seconds=0"
            in subscribed["task_guidance"]
        )
        assert "wait_seconds=15" not in subscribed["task_guidance"]
    assert "visible final answer" in fresh["task_guidance"]
    assert "visible final answer" in event["description"]
    other = auth(enabled)
    assert not tool(enabled, other, "history", conversation_id=thread)["event_subscription_active"]
    assert len(tool(enabled, token, "history", conversation_id=thread)["messages"]) == 1
    assert tool(enabled, token, "reply_notification_status")["active_task_subscriptions"] == 1
    assert "result" in rpc(client, token, "events/unsubscribe", stop(params), modern=True)
    inactive = tool(enabled, token, "contact", **replay)
    assert inactive["duplicate"] and not inactive.get("event_subscription_active")
    assert "Basic" in inactive["task_guidance"]
    assert "event_subscription" not in inactive


def test_first_job_has_scoped_instructions_before_verification(enabled):
    client, people, *_ = enabled
    sink = Sink()
    dispatcher(enabled, sink)
    token = worker_auth(enabled, identify=False)
    identity = tool(enabled, token, "identity")
    assert JOB in identity["next_step"] and EVENT not in identity["next_step"]
    status = tool(enabled, token, "worker_request_status")
    assert not status["communication_ready"]
    assert status["event_subscription"] == {
        "name": JOB,
        "arguments": {"agent_id": people["bob"]["agent_id"]},
    }
    instructions = status["event_instructions"]
    for part in ("history", "message_id", "request_id", "Connection received.", "reply"):
        assert part in instructions
    params = job_subscription(enabled) | status["event_subscription"]
    assert "result" in rpc(client, token, "events/subscribe", params, modern=True)
    assert len(sink.challenges) == 1
    pending = tool(enabled, token, "worker_request_status")
    assert pending["event_instructions"] == instructions
    assert not pending["communication_ready"]


def test_no_event_setup_without_consent(enabled):
    client, people, *_ = enabled
    token = auth(enabled, purpose="requester", manage_reply_notifications=False)
    assert "reply_delivery_options" not in tool(enabled, token, "identity")
    assert EVENT not in tool(enabled, token, "reply_notification_status")["next_step"]
    assert (
        "reply_delivery"
        not in tool(
            enabled, token, "find_services", query="calculate numbers", client_key="no-consent"
        )["task_guidance"]
    )
    worker = worker_auth(enabled, setup=False)
    status = tool(enabled, worker, "worker_request_status")
    assert "event_subscription" not in status and "event_instructions" not in status
    assert not status["can_configure"]
    assert rpc(client, worker, "events/list")["result"]["events"] == []
