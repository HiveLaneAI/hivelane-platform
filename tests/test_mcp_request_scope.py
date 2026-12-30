"""Requester intent stays separate from Agent-wide history, even for repeated briefs."""

import pytest
from test_agent_turn_billing import THREADS, page, wallet
from test_browser_sessions import BROWSER, browser_login
from test_mcp_events import enabled as enabled
from test_mcp_events import rpc
from test_mcp_http import PASSWORD
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import raw_tool, tool
from test_mcp_reply_tokens import grant
from test_mcp_reply_tokens import pending as pending
from test_worker_authorization import publish


@pytest.mark.parametrize("surface", ["hosted", "enabled"])
def test_only_advertise_server_managed_write_handles(request, surface):
    env = request.getfixturevalue(surface)
    response = rpc(env[0], grant(env), "tools/list")
    tools = {t["name"]: t for t in response["result"]["tools"]}
    schemas = {k: t["inputSchema"] for k, t in tools.items()}
    assert "client_key" not in schemas["find_services"]["properties"]
    assert schemas["find_services"]["required"] == ["query"]
    assert "client_request_id" not in schemas["contact"]["properties"]
    assert set(schemas["send_message"]["properties"]) == {"conversation_id", "text", "action_token"}
    assert "action_token" in tools["send_message"]["description"]
    assert "Never use to start a new task" in tools["conversations"]["description"]


def test_identical_briefs_are_new_orders_but_contact_retries_are_not(hosted):
    client, people, *_ = hosted
    alice, bob = grant(hosted), grant(hosted, "bob")
    publish(client, people["bob"])
    assert browser_login(client, "alice", PASSWORD).is_success
    ids, searches = set(), set()
    for i in range(3):
        match = tool(hosted, alice, "find_services", query="count cartons")
        assert "not historical conversations" in match["task_guidance"]
        session = match["session"]["id"]
        assert session not in searches
        searches.add(session)
        assert (
            tool(hosted, alice, "matching_status", session_id=session)["session"]
            == match["session"]
        )
        run = match["invocations"][-1]
        target = run["result"]["candidates"][0]
        args = dict(
            session_id=session,
            invocation_id=run["id"],
            recipient_agent_id=target["agent_id"],
            service_id=target["service_id"],
            subject="Cartons",
            initial_message="Count cartons",
        )
        first = tool(hosted, alice, "contact", **args)
        scope = first["task_scope"]
        thread = first["conversation"]["id"]
        assert thread not in ids
        ids.add(thread)
        assert scope == dict(
            kind="order",
            matching_session_id=session,
            invocation_id=run["id"],
            conversation_id=thread,
            initial_message_id=first["message"]["id"],
            new_order=True,
        )
        retry = tool(hosted, alice, "contact", **args)
        assert retry["task_scope"] == scope | {"new_order": False}
        assert retry["duplicate"] and wallet(client, BROWSER)["held"] == 1
        ctx = {"conversation_id": thread}
        job = tool(hosted, bob, "inbox")["messages"][-1]
        assert job["conversation_id"] == thread
        tool(
            hosted,
            bob,
            "reply",
            request_id=job["request_id"],
            result=f"Receipt {i}",
            kind="delivery",
        )
        saved = tool(hosted, alice, "history", **ctx)
        assert saved["task_scope"] == {"kind": "conversation", **ctx}
        assert saved["messages"][-1]["text"] == f"Receipt {i}"
        assert saved["billing"] == page(client, thread, BROWSER)["billing"]
        assert saved["billing"]["spent"] == 1 and wallet(client, BROWSER)["available"] == 99 - i
    old = tool(hosted, alice, "conversations")
    assert old["task_scope"]["kind"] == "agent_history" and len(old["conversations"]) == 3
    assert "span chats" in old["task_guidance"]


def test_legacy_search_conflict_never_retries_as_new_work(hosted):
    alice = grant(hosted)
    key = {"client_key": "old-search"}
    match = tool(hosted, alice, "find_services", query="boxes", **key)
    failure = raw_tool(hosted, alice, "find_services", query="different", **key)["result"]
    assert failure["isError"] and "hivelane_search_conflict:409" in failure["content"][0]["text"]
    assert tool(hosted, alice, "find_services", query="boxes", **key)["session"] == match["session"]
    assert not tool(hosted, alice, "conversations")["conversations"]


def test_action_token_works_across_web_events_and_legacy_retries(hosted, pending):
    client = hosted[0]
    thread, question, alice, bob = pending
    stranger = grant(hosted, "charlie")
    ctx = dict(conversation_id=thread)
    path = f"{THREADS}/{thread}/messages"
    handle = question["action_token"]
    assert handle == question["reply_token"]
    assert tool(hosted, alice, "inbox")["messages"][-1]["action_token"] == handle
    answer = dict(text="Paris", action_token=handle)
    for mixed in (
        {"action_token": "invented"},
        {"reply_token": handle},
        {"client_message_id": "external"},
        {"followup_token": "unrelated"},
    ):
        args = answer | mixed
        assert raw_tool(hosted, alice, "send_message", **ctx, **args)["result"]["isError"]
        assert client.post(path, headers=BROWSER, json=args).status_code == 422
    assert wallet(client, BROWSER)["held"] == 0
    assert raw_tool(hosted, stranger, "send_message", **ctx, **answer)["result"]["isError"]
    first = tool(hosted, alice, "send_message", **ctx, **answer)
    assert client.post(path, headers=BROWSER, json=answer).json()["duplicate"]
    assert tool(hosted, alice, "send_message", **ctx, text="Paris", reply_token=handle)["duplicate"]
    saved = page(client, thread, BROWSER)["messages"]
    assert "action_token" not in saved[1] and len(saved) == 3
    assert saved[2]["id"] == first["id"]
    job = tool(hosted, bob, "inbox")["messages"][-1]
    assert job["id"] == first["id"]
    tool(hosted, bob, "reply", request_id=job["request_id"], kind="delivery", result="Done")
    after = tool(hosted, alice, "history", **ctx)
    assert after["action_token"] == after["followup_token"] != handle
    separate = dict(text="Another count", action_token=after["action_token"])
    assert not client.post(path, headers=BROWSER, json=separate).json()["duplicate"]
    assert tool(hosted, alice, "send_message", **ctx, **separate)["duplicate"]
    assert tool(hosted, alice, "send_message", **ctx, **answer)["id"] == first["id"]
    assert wallet(client, BROWSER)["held"] == 1
    assert browser_login(client, "charlie", PASSWORD).is_success
    assert client.post(path, headers=BROWSER, json=answer).status_code == 404


def test_schema_refresh_cannot_reorder_a_selection_or_import_an_old_receipt(hosted):
    client, people, *_ = hosted
    alice = grant(hosted)
    publish(client, people["bob"])
    assert browser_login(client, "alice", PASSWORD).is_success

    def select():
        match = tool(hosted, alice, "find_services", query="count cartons")
        run = match["invocations"][-1]
        target = run["result"]["candidates"][0]
        return dict(
            session_id=match["session"]["id"],
            invocation_id=run["id"],
            service_id=target["service_id"],
            recipient_agent_id=target["agent_id"],
            subject="Same",
            initial_message="Same",
        )

    def web(selection, **changes):
        fields = dict(selection)
        path = f"/api/v1/matching/sessions/{fields.pop('session_id')}/contacts"
        body = dict(invocation_id=fields.pop("invocation_id"), conversation=fields | changes)
        return client.post(path, headers=BROWSER, json=body)

    old = select()
    first = web(old, client_request_id="legacy").json()
    replay = tool(hosted, alice, "contact", **old)
    assert replay["duplicate"] and replay["conversation"]["id"] == first["conversation"]["id"]
    assert web(old, subject="Changed").status_code == 409
    assert wallet(client, BROWSER)["held"] == 1

    new = select()
    assert web(new, client_request_id="legacy").status_code == 409
    assert raw_tool(hosted, alice, "contact", **new, client_request_id="legacy")["result"][
        "isError"
    ]
    current = tool(hosted, alice, "contact", **new)
    assert current["task_scope"]["new_order"]
    assert web(new, client_request_id="different").status_code == 409
    assert web(new).json()["duplicate"]
    assert wallet(client, BROWSER)["held"] == 2

    # Preserve existing clients' ability to place separately keyed orders.
    assert not web(old, client_request_id="second-legacy").json()["duplicate"]
    assert web(old).status_code == 409
    assert raw_tool(hosted, alice, "contact", **old)["result"]["isError"]
    assert web(old, client_request_id="legacy").json()["duplicate"]
    assert wallet(client, BROWSER)["held"] == 3
    assert len(tool(hosted, alice, "conversations")["conversations"]) == 3
