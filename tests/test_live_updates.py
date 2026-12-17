import asyncio
import json
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import patch

from test_worker_authorization import publish, send, setup
from test_workspace_actors import PERSONAL, login

from hivelane.api.event_stream import inbox_events
from hivelane.api.routers import messaging


def conversation(client, people, sender, recipient, key):
    response = client.post(
        "/api/conversations",
        headers=people[sender]["agent"],
        json={
            "recipient_agent_id": people[recipient]["agent_id"],
            "subject": key,
            "initial_message": "Synthetic request",
            "client_request_id": key,
        },
    )
    assert response.status_code == 200
    return response.json()["conversation"]["id"]


def message(client, people, sender, identifier, key):
    response = client.post(
        f"/api/conversations/{identifier}/messages",
        headers=people[sender]["agent"],
        json={"text": "Saved answer", "client_message_id": key, "requires_response": False},
    )
    assert response.status_code == 200
    return response.json()


def payload(frame):
    return json.loads(frame.split("data: ", 1)[1])


def poll_events(client, monkeypatch, headers, *changes, owned=False):
    """Use the real authenticated route, stopping after a poll per change."""

    async def bounded(*args, **kwargs):
        stream = inbox_events(*args, **kwargs, heartbeat_seconds=0, poll_seconds=0)
        async with aclosing(stream):
            yield await anext(stream)
            for change in changes:
                await asyncio.to_thread(change)
                async for frame in stream:
                    yield frame
                    if "event: heartbeat" in frame:
                        break

    monkeypatch.setattr(messaging, "inbox_events", bounded)
    result = client.get("/api/conversations/events", headers=headers, params={"owned": owned})
    result.raise_for_status()
    ready, ticks = result.text.split("\n\n", 1)
    assert "event: ready" in ready
    frames = ticks.split("event: heartbeat\ndata: {}\n\n")
    assert len(frames) == len(changes) + 1 and not frames[-1]
    return payload(ready), frames[:-1]


TASKS = "event: tasks\ndata: {}\n\n"


def test_completion_notifies_an_open_stream_without_advancing_the_message_cursor(
    pilot, monkeypatch
):
    client, people, _ = pilot
    service = publish(client, people["bob"])
    thread = send(client, people, service_id=service).json()["conversation"]["id"]
    reply = message(client, people, "bob", thread, "reply")
    owner = login(client, people["alice"])

    def complete():
        client.post(
            f"/api/conversations/{thread}/decision", headers=owner, json={"decision": "complete"}
        ).raise_for_status()

    ready, ticks = poll_events(client, monkeypatch, owner, complete, lambda: None)
    assert ready["cursor"] == reply["id"]
    assert ticks == [TASKS, ""]
    assert (
        client.get("/api/conversations", headers=owner).json()["conversations"][0]["job_status"]
        == "completed"
    )


def test_owned_task_updates_are_explicit_and_do_not_expand_message_access(pilot, monkeypatch):
    client, people, _ = pilot
    service = publish(client, people["bob"])
    thread = send(client, people, service_id=service).json()["conversation"]["id"]
    owner = login(client, people["alice"])
    personal = client.get("/api/me", headers=PERSONAL).json()["agent_id"]

    def reply():
        message(client, people, "bob", thread, "agent-reply")

    def follow_up():
        message(client, people, "alice", thread, "follow-up")

    def cancel():
        client.post(
            f"/api/conversations/{thread}/decision", headers=owner, json={"decision": "cancel"}
        ).raise_for_status()

    _, ticks = poll_events(client, monkeypatch, PERSONAL, reply)
    assert ticks == [""]
    for role in ("agent", "owner"):
        assert (
            client.get(
                "/api/conversations/events?owned=true", headers=people["alice"][role]
            ).status_code
            == 403
        )
    ready, ticks = poll_events(client, monkeypatch, PERSONAL, follow_up, cancel, owned=True)
    assert ready == {"agent_id": personal, "cursor": 0}
    assert ticks == [TASKS, TASKS]
    assert client.get(f"/api/conversations/{thread}/messages", headers=PERSONAL).status_code == 404


def test_task_stream_ignores_nonparticipants_and_hidden_worker_requests(pilot, monkeypatch):
    client, people, _ = pilot
    setup(pilot)
    service = publish(client, people["bob"], acceptance="manual")
    thread = send(client, people, service_id=service).json()["conversation"]["id"]
    path = f"/api/conversations/{thread}/decision"

    def decline():
        client.post(
            path, headers=people["bob"]["owner"], json={"decision": "decline"}
        ).raise_for_status()

    def pending():
        send(client, people, service_id=service, client_request_id="new").raise_for_status()

    _, ticks = poll_events(client, monkeypatch, people["bob"]["agent"], decline, pending)
    assert ticks == ["", ""]
    # Approval must wake the Worker even if a newer message moved its cursor
    # beyond the initial request while it was hidden.
    conversation(client, people, "alice", "bob", "newer")

    def approve():
        task = send(client, people, service_id=service, client_request_id="new").json()
        client.post(
            f"/api/conversations/{task['conversation']['id']}/decision",
            headers=people["bob"]["owner"],
            json={"decision": "approve"},
        ).raise_for_status()

    _, ticks = poll_events(client, monkeypatch, people["bob"]["agent"], approve)
    assert ticks == [TASKS]
    owner = login(client, people["charlie"], "charlie")

    def unrelated():
        send(client, people, service_id=service, client_request_id="private").raise_for_status()

    _, ticks = poll_events(client, monkeypatch, owner, unrelated, owned=True)
    assert ticks == [""]


def test_idle_stream_skips_history_reads_without_skipping_replay_pages(pilot):
    client, people, db = pilot
    thread = conversation(client, people, "alice", "bob", "history")
    actor = people["alice"]["agent_id"]
    with db.connect() as connection:
        connection.executemany(
            """INSERT INTO messages(conversation_id,sender_id,text,client_message_id,
                   requires_response,created_at) VALUES(?,?,'history',?,0,0)""",
            [(thread, actor, f"history-{i}") for i in range(100)],
        )
    messaging = client.app.state.messaging
    with (
        messaging.watch_events(actor) as (latest, poll),
        patch.object(messaging.repository, "task_snapshot") as snapshot,
        patch.object(messaging, "updates", wraps=messaging.updates) as updates,
    ):
        page, changed = poll(0)
        assert not changed and len(page) == 100
        assert poll(page[-1]["id"]) == ([{"id": latest, "conversation_id": thread}], False)
        assert poll(latest) == ([], False)
        assert updates.call_count == 2
        snapshot.assert_not_called()


def test_stream_notifies_only_owned_conversations_and_rechecks_revocation(pilot):
    client, people, _ = pilot
    mine = conversation(client, people, "alice", "bob", "mine")
    foreign = conversation(client, people, "bob", "charlie", "foreign")
    token = people["alice"]["owner"]["Authorization"].split()[1]
    principal = client.app.state.auth.authenticate(token)

    async def disconnected():
        return False

    request = SimpleNamespace(app=client.app, is_disconnected=disconnected)

    async def check():
        stream = inbox_events(request, principal, token, None, poll_seconds=0.001)
        try:
            ready = await anext(stream)
            assert "event: ready" in ready
            cursor = payload(ready)["cursor"]
            message(client, people, "bob", foreign, "private-other")
            expected = message(client, people, "bob", mine, "reply-mine")
            update = await asyncio.wait_for(anext(stream), timeout=2)
            assert payload(update) == {"conversation_ids": [mine]}
            assert "Saved answer" not in update and foreign not in update
            assert f"id: {expected['id']}\n" in update
            # A reconnect replays metadata from a durable message cursor.
            replay = inbox_events(request, principal, token, cursor, poll_seconds=0.001)
            try:
                assert payload(await anext(replay))["cursor"] == cursor
                assert payload(await anext(replay)) == {"conversation_ids": [mine]}
            finally:
                await replay.aclose()
            client.app.state.auth.logout(token)
            assert "event: session-ended" in await asyncio.wait_for(anext(stream), timeout=2)
        finally:
            await stream.aclose()

    asyncio.run(check())


def test_durable_updates_are_paginated_and_conversations_follow_recent_messages(pilot):
    client, people, _ = pilot
    first = conversation(client, people, "alice", "bob", "first")
    second = conversation(client, people, "alice", "charlie", "second")
    messaging = client.app.state.messaging
    actor = people["alice"]["agent_id"]
    initial = messaging.latest_message_id(actor)
    last = message(client, people, "bob", first, "recent-first")
    assert messaging.conversations(actor, 100, 0)[0]["id"] == first
    assert messaging.updates(actor, initial) == [{"id": last["id"], "conversation_id": first}]
    assert messaging.updates(actor, last["id"]) == []
    all_rows = messaging.updates(actor, 0, 1)
    assert len(all_rows) == 1
    assert messaging.updates(actor, all_rows[0]["id"], 1)[0]["conversation_id"] == second
    assert client.get("/api/conversations/events").status_code == 401
    assert (
        client.get(
            "/api/conversations/events?after=-1", headers=people["alice"]["agent"]
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/conversations/events",
            headers={**people["alice"]["agent"], "Last-Event-ID": "invalid"},
        ).status_code
        == 400
    )
