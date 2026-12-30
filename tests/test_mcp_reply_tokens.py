"""A linked question has one answer across browser, MCP grants, reads and retries."""

import asyncio

import pytest
from test_agent_turn_billing import THREADS, page, wallet
from test_browser_sessions import BROWSER, browser_login
from test_mcp_http import PASSWORD, mcp_session, tokens
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import raw_tool, tool
from test_worker_authorization import publish, send


def grant(env, username="alice", **options):
    return tokens(env[0], env[1], username, **options)[1]["access_token"]


def ask(env, bob, after=0):
    (job,) = tool(env, bob, "inbox", after=after)["messages"]
    tool(
        env, bob, "reply", request_id=job["request_id"], kind="question", result="Which warehouse?"
    )


@pytest.fixture
def pending(hosted):
    client, people, *_ = hosted
    alice, bob = grant(hosted), grant(hosted, "bob")
    service = publish(client, people["bob"])
    assert browser_login(client, "alice", PASSWORD).is_success
    browser = {**people, "alice": {"owner": BROWSER}}
    order = send(client, browser, service_id=service).json()
    thread = order["conversation"]["id"]
    assert wallet(client, BROWSER)["held"] == 1
    ask(hosted, bob)
    history = page(client, thread, BROWSER)
    assert "followup_token" not in history
    question = history["messages"][-1]
    assert question["reply_status"] == "open" and question["reply_token"]
    assert wallet(client, BROWSER)["held"] == 0
    return thread, question, alice, bob


def test_lost_response_and_repeated_polls_across_turns(hosted, pending, monkeypatch):
    client = hosted[0]
    thread, question, alice, bob = pending
    path = f"{THREADS}/{thread}/messages"
    history = {"conversation_id": thread, "limit": 1}
    first = tool(hosted, alice, "history", **history)
    history["after"] = first["next_after"]
    body = {"reply_token": question["reply_token"], "text": "London"}

    def check_reads(status, answer=None):
        for method, filters in [("history", history), ("inbox", {"limit": 1})]:
            (row,) = tool(hosted, alice, method, **filters)["messages"]
            assert row["id"] == question["id"]
            assert row["reply_token"] == body["reply_token"]
            assert row["reply_status"] == status
            assert row.get("answered_message_id") == answer

    check_reads("open")
    check_reads("open")

    # Drop the successful response before the browser can read its message ID.
    def lose_response(response):
        response.raise_for_status()
        raise TimeoutError("lost response")

    with monkeypatch.context() as patch:
        patch.setitem(client.event_hooks, "response", [lose_response])
        with pytest.raises(TimeoutError, match="lost response"):
            client.post(path, headers=BROWSER, json=body)

    def retry():
        result = tool(hosted, alice, "send_message", conversation_id=thread, **body)
        assert result["duplicate"]
        return result["id"]

    answer = retry()
    assert wallet(client, BROWSER)["held"] == 1
    check_reads("answered", answer)
    ask(hosted, bob, question["id"])
    _, old, sent, new = page(client, thread, BROWSER)["messages"]
    assert old["answered_message_id"] == sent["id"] == answer
    assert new["reply_token"] != old["reply_token"]
    assert retry() == answer
    assert wallet(client, BROWSER)["held"] == 0
    # Identical text is legitimate in a subsequent turn, even in the same conversation.
    fresh = {**body, "reply_token": new["reply_token"]}
    next_answer = client.post(path, headers=BROWSER, json=fresh).json()
    assert not next_answer["duplicate"] and next_answer["id"] != answer
    assert wallet(client, BROWSER)["held"] == 1


@pytest.mark.parametrize("alternative", ["London", "Madrid"])
def test_two_oauth_sessions_race_for_one_answer_and_settlement(hosted, pending, alternative):
    client, people, *_ = hosted
    thread, question, alice, bob = pending
    second = grant(hosted)
    assert alice != second
    args = {"conversation_id": thread, "reply_token": question["reply_token"]}

    async def race():
        barrier = asyncio.Barrier(2)

        async def compete(token, text):
            async def submit(sdk):
                await asyncio.wait_for(barrier.wait(), timeout=10)
                return await sdk.call_tool("send_message", {**args, "text": text})

            return await mcp_session(client, token, submit)

        return await asyncio.gather(compete(alice, "London"), compete(second, alternative))

    results = asyncio.run(race())
    accepted = [r.structured_content for r in results if not r.is_error]
    expected = [False, True] if alternative == "London" else [False]
    assert sorted(r["duplicate"] for r in accepted) == expected
    for result in results:
        if result.is_error:
            assert "hivelane_send_rejected:409" in result.content[0].text
    assert wallet(client, BROWSER)["held"] == 1
    (job,) = tool(hosted, bob, "inbox", after=question["id"])["messages"]
    assert {r["id"] for r in accepted} == {job["id"]}
    assert job["text"] == ("London" if not results[0].is_error else alternative)
    path = f"{THREADS}/{thread}/messages"
    body = {"reply_token": question["reply_token"], "text": "Berlin"}
    assert client.post(path, headers=BROWSER, json=body).status_code == 409
    assert "followup_token" not in page(client, thread, BROWSER)
    delivery = dict(request_id=job["request_id"], result="There are 5 cartons.", kind="delivery")
    assert not tool(hosted, bob, "reply", **delivery)["duplicate"]
    assert tool(hosted, bob, "reply", **delivery)["duplicate"]
    body["text"] = job["text"]
    assert client.post(path, headers=BROWSER, json=body).json()["duplicate"]
    snapshot = page(client, thread, BROWSER)
    assert len(snapshot["messages"]) == 4
    # An old page cannot issue a fresh operation for a delivery the reader has not seen.
    early = tool(hosted, alice, "history", conversation_id=thread, limit=3)
    assert early["next_after"] == job["id"] and "followup_token" not in early
    current = tool(hosted, second, "history", conversation_id=thread, after=early["next_after"])
    assert current["messages"][0]["reply_kind"] == "delivery"
    assert current["followup_token"] == snapshot["followup_token"]
    assert "followup_token" not in tool(hosted, bob, "history", conversation_id=thread)
    assert snapshot["billing"] == dict(turns=1, spent=1, earned=1, held=0, pending=0)
    assert wallet(client, BROWSER)["available"] == 99
    assert wallet(client, people["bob"]["owner"])["available"] == 101


def test_answer_requires_the_right_conversation_actor_and_permission(hosted, pending):
    client, people, *_ = hosted
    thread, question, alice, bob = pending
    other = send(client, people, client_request_id="elsewhere").json()["conversation"]["id"]
    limited = grant(hosted, scope="hivelane:discover")
    messages_only = grant(hosted, scope="hivelane:messages")
    charlie = grant(hosted, "charlie")
    body = {"reply_token": question["reply_token"], "text": "London"}
    path = f"{THREADS}/{thread}/messages"
    readable = tool(hosted, messages_only, "history", conversation_id=thread)
    assert readable["messages"][-1]["reply_token"] == body["reply_token"]
    for token, target in [
        (charlie, thread),
        (bob, thread),
        (alice, other),
        (limited, thread),
        (messages_only, thread),
    ]:
        error = raw_tool(hosted, token, "send_message", conversation_id=target, **body)
        assert error["result"]["isError"]
    for token in (limited, charlie):
        assert raw_tool(hosted, token, "history", conversation_id=thread)["result"]["isError"]
    worker_view = tool(hosted, bob, "history", conversation_id=thread)["messages"]
    assert "reply_token" not in worker_view[-1]
    wrong = f"{THREADS}/{other}/messages"
    assert client.post(wrong, headers=BROWSER, json=body).status_code == 404
    invalid = {**body, "reply_token": "not-a-valid-token"}
    assert client.post(path, headers=BROWSER, json=invalid).status_code in (404, 422)
    for username in ("bob", "charlie"):
        assert browser_login(client, username, PASSWORD).is_success
        assert client.post(path, headers=BROWSER, json=body).status_code == 404
    assert client.get(path, headers=BROWSER).status_code == 404
    assert "reply_token" not in page(client, thread, people["bob"]["owner"])["messages"][-1]
    assert wallet(client, people["alice"]["owner"])["held"] == 0
    assert not tool(hosted, alice, "send_message", conversation_id=thread, **body)["duplicate"]


def test_first_order_uses_the_selected_recommendation_across_mcp_and_web(hosted):
    client, people, *_ = hosted
    publish(client, people["bob"])
    alice = grant(hosted)
    match = tool(hosted, alice, "find_services", query="count cartons", client_key="boxes")
    run = match["invocations"][-1]
    target = run["result"]["candidates"][0]
    args = dict(session_id=match["session"]["id"], invocation_id=run["id"])
    brief = dict(
        recipient_agent_id=target["agent_id"],
        service_id=target["service_id"],
        subject="Cartons",
        initial_message="Count 37 cartons",
    )
    first = tool(hosted, alice, "contact", **args, **brief)
    second = tool(hosted, grant(hosted), "contact", **args, **brief)
    assert not first["duplicate"] and second["duplicate"]
    assert first["message"]["id"] == second["message"]["id"]
    assert browser_login(client, "alice", PASSWORD).is_success
    path = f"/api/v1/matching/sessions/{args['session_id']}/contacts"
    body = dict(invocation_id=run["id"], conversation=brief)
    replay = client.post(path, headers=BROWSER, json=body).json()
    assert replay["duplicate"] and replay["conversation"]["id"] == first["conversation"]["id"]
    brief["initial_message"] = "Different order"
    assert client.post(path, headers=BROWSER, json=body).status_code == 409
    assert wallet(client, BROWSER)["held"] == 1


def test_followup_after_delivery_is_separate_and_safe_to_retry(hosted, pending):
    client = hosted[0]
    thread, question, alice, bob = pending
    ctx = dict(conversation_id=thread)
    path = f"{THREADS}/{thread}/messages"
    answer = tool(
        hosted, alice, "send_message", **ctx, reply_token=question["reply_token"], text="Paris"
    )

    def deliver(mid):
        (job,) = tool(hosted, bob, "inbox", after=mid - 1)["messages"]
        tool(
            hosted,
            bob,
            "reply",
            request_id=job["request_id"],
            result="Delivered five boxes.",
            kind="delivery",
        )
        return tool(hosted, alice, "history", **ctx)["followup_token"]

    first = deliver(answer["id"])
    assert wallet(client, BROWSER)["available"] == 99
    # An old client echoes the id from the receipt after the Worker has replied.
    echo = {"text": "Paris", "client_message_id": answer["client_message_id"]}
    assert client.post(path, headers=BROWSER, json=echo).json()["duplicate"]
    follow = {"text": "Paris", "followup_token": first}
    sent = tool(hosted, alice, "send_message", **ctx, **follow)
    assert sent["id"] != answer["id"] and not sent["duplicate"]
    assert client.post(path, headers=BROWSER, json=follow).json()["duplicate"]
    assert client.post(path, headers=BROWSER, json=follow | {"text": "New"}).status_code == 409
    assert wallet(client, BROWSER)["held"] == 1
    second = deliver(sent["id"])
    assert first != second
    replay = tool(hosted, alice, "send_message", **ctx, **follow)
    assert replay["id"] == sent["id"] and replay["duplicate"]
    assert client.post(
        path, headers=BROWSER, json={"client_message_id": "initial:my-own-key", "text": "New"}
    ).is_success
    assert (
        client.post(path, headers=BROWSER, json=follow | {"followup_token": second}).status_code
        == 409
    )
    assert wallet(client, BROWSER)["held"] == 1
    assert wallet(client, BROWSER)["spent"] == 2


@pytest.mark.parametrize("legacy_first", [True, False])
def test_mixed_clients_do_not_answer_a_question_twice(hosted, pending, legacy_first):
    client = hosted[0]
    thread, question, alice, _ = pending
    path = f"{THREADS}/{thread}/messages"
    legacy = dict(client_message_id="reply:clarify-audience-001", text="Tokyo")
    answer = dict(reply_token=question["reply_token"], text="Tokyo")
    first, other = (legacy, answer) if legacy_first else (answer, legacy)
    result = tool(hosted, alice, "send_message", conversation_id=thread, **first)
    if legacy_first:
        assert result["client_message_id"] == legacy["client_message_id"]
    assert client.post(path, headers=BROWSER, json=first).json()["duplicate"]
    assert client.post(path, headers=BROWSER, json=other).status_code == 409
    assert client.post(path, headers=BROWSER, json=other | {"text": "Changed"}).status_code == 409
    assert wallet(client, BROWSER)["held"] == 1
    rows = page(client, thread, BROWSER)["messages"]
    assert len(rows) == 3
    assert rows[1]["reply_status"] == ("superseded" if legacy_first else "answered")


def test_missing_or_ambiguous_tokens_and_closed_questions_fail_safely(hosted, pending):
    client = hosted[0]
    thread, question, alice, _ = pending
    path = f"{THREADS}/{thread}"
    one = dict(reply_token=question["reply_token"], text="Berlin")
    for body in (
        {"text": "Berlin"},
        one | {"client_message_id": "other"},
        one | {"followup_token": "extra"},
    ):
        response = raw_tool(hosted, alice, "send_message", conversation_id=thread, **body)
        assert response["result"]["isError"]
        assert "hivelane_send_rejected:422" in response["result"]["content"][0]["text"]
        assert client.post(path + "/messages", headers=BROWSER, json=body).status_code == 422
    client.post(path + "/decision", headers=BROWSER, json={"decision": "cancel"}).raise_for_status()
    assert page(client, thread, BROWSER)["messages"][-1]["reply_status"] == "closed"
    assert client.post(path + "/messages", headers=BROWSER, json=one).status_code == 409
    assert wallet(client, BROWSER)["held"] == 0


def test_parallel_worker_questions_and_independent_work_do_not_cancel_one_another(hosted):
    client, people, *_ = hosted
    alice, bob = grant(hosted), grant(hosted, "bob")
    assert browser_login(client, "alice", PASSWORD).is_success
    service = publish(client, people["bob"])
    thread = send(client, people, service_id=service).json()["conversation"]["id"]
    ctx = dict(conversation_id=thread)
    for n in range(2):
        tool(
            hosted, alice, "send_message", **ctx, client_message_id=f"order-{n}", text=f"Order {n}"
        )
    jobs = tool(hosted, bob, "inbox")["messages"]
    for job, kind in zip(jobs, ["question", "question", "delivery"], strict=True):
        tool(hosted, bob, "reply", request_id=job["request_id"], kind=kind, result="A box of 24")
    history = tool(hosted, alice, "history", **ctx)
    extra = history["followup_token"]
    tool(hosted, alice, "send_message", **ctx, followup_token=extra, text="Recount")
    for q in reversed(history["messages"][3:5]):
        response = tool(
            hosted, alice, "send_message", **ctx, reply_token=q["reply_token"], text="Yes"
        )
        assert not response["duplicate"]
    current = tool(hosted, alice, "history", **ctx)
    assert [m["reply_status"] for m in current["messages"][3:5]] == ["answered"] * 2
    assert wallet(client, BROWSER)["held"] == 3
