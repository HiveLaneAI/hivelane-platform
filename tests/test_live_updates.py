import asyncio
import json
from types import SimpleNamespace

from hivelane.api.event_stream import inbox_events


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
