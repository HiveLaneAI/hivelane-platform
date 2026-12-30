"""Authenticated guidance for clients that discover tools after sign-in."""

from test_mcp_events import auth, rpc
from test_mcp_events import enabled as enabled
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import tool, worker_auth
from test_mcp_stream import push as push


def test_resume_guidance_survives_a_tools_refresh_without_a_new_initialize(push):
    client, _, db, _ = push
    grant = auth(push)
    catalog = rpc(client, grant, "tools/list", modern=True)["result"]["tools"]
    identity = next(item for item in catalog if item["name"] == "identity")
    text = identity["description"]
    assert text.index("call identity first") < text.index("resume it in this chat")
    assert "after identity verification" in text and "Never resend" in text
    with db.connect() as c:
        assert c.execute("SELECT identity_verified_at FROM oauth_grants").fetchone()[0] is None
        assert c.execute("SELECT count(*) FROM mcp_reply_routes").fetchone()[0] == 0


def test_worker_and_requester_check_native_tools_before_polling(push):
    client = push[0]
    grant = worker_auth(push, purpose="both", identify=False)

    # This host exposes deferred tools without declaring the extension at discovery.
    def call(name):
        result = rpc(
            client,
            grant,
            "tools/call",
            {"name": name, "arguments": {}},
            modern=True,
            client_extensions={},
        )["result"]
        assert not result.get("isError")
        return result["structuredContent"]

    identity = call("identity")
    assert "events" in identity["reply_delivery_options"]
    assert "events" in identity["job_delivery_options"]
    step = identity["next_step"]
    assert "Server modes: push" in step and "webhook" not in step
    assert "Host support is unknown" in step and "platform name" in step
    assert "wait_seconds=0" in step and "wait_seconds=15" not in step
    worker = step.split("Call worker_request_status")[1]
    assert worker.index("deferred tools") < worker.index("job.requested")
    assert "Do not poll while subscribing or subscribed" in worker
    assert "only when polling is allowed" in worker
    status = call("worker_request_status")
    step = status["next_step"]
    assert step.index("no mode matches or the owner chose Basic") < step.index("inbox(")
    assert "Do not poll while subscribing or subscribed" in step
    assert not status["communication_ready"]


def test_callback_is_host_supplied_and_not_offered_without_notification_consent(enabled):
    authorized = auth(enabled)
    guidance = tool(enabled, authorized, "identity")["next_step"]
    assert "Server modes: webhook" in guidance
    assert "host supplies its own private callback" in guidance
    assert "Never ask the owner to configure one" in guidance
    requester = auth(enabled, purpose="requester", manage_reply_notifications=False)
    worker = worker_auth(enabled, setup=False, identify=False)
    for token, check in ((requester, "history("), (worker, "inbox(")):
        identity = tool(enabled, token, "identity")
        assert "reply_delivery_options" not in identity and "job_delivery_options" not in identity
        assert check in identity["next_step"] and "webhook" not in identity["next_step"]
        assert (
            "McpEvents" not in identity["next_step"]
            and "job.requested" not in identity["next_step"]
        )
