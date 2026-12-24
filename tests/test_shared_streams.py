"""Only equivalent subscribers share change checks. Access and cursors stay per connection."""

import asyncio
from contextlib import AsyncExitStack, ExitStack, aclosing
from types import SimpleNamespace
from unittest.mock import patch

from conftest import CHANGED_PASSWORD
from test_live_updates import conversation, message, payload
from test_worker_authorization import publish, send, setup

from hivelane.api.event_stream import inbox_events
from hivelane.api.routers.hosted import events
from hivelane.db import Database


def request_for(client):
    async def disconnected():
        return False

    return SimpleNamespace(app=client.app, is_disconnected=disconnected)


def test_tabs_share_message_reads_but_reauthorize_each_session_and_replay(pilot):
    client, people, _ = pilot
    state = client.app.state
    mine = conversation(client, people, "alice", "bob", "mine")
    other = conversation(client, people, "bob", "charlie", "other")
    first = people["alice"]["owner"]["Authorization"].split()[1]
    second = state.auth.login("alice", CHANGED_PASSWORD)["access_token"]
    principal = state.auth.authenticate(first)
    request = request_for(client)
    messaging = state.messaging

    async def check():
        async with AsyncExitStack() as stack:
            streams = []
            for token in [first, *([second] * 7)]:
                stream = inbox_events(
                    request, principal, token, None, poll_seconds=0, heartbeat_seconds=0
                )
                streams.append(await stack.enter_async_context(aclosing(stream)))

            async def read():
                with patch.object(
                    state.auth, "authenticate", wraps=state.auth.authenticate
                ) as auth:
                    frames = await asyncio.gather(*(anext(stream) for stream in streams))
                    assert auth.call_count == len(streams)
                    return frames

            repo = messaging.repository
            with (
                patch.object(repo, "task_snapshot", wraps=repo.task_snapshot) as tasks,
                patch.object(repo, "latest_message_id", wraps=repo.latest_message_id) as latest,
            ):
                ready = await asyncio.gather(*(anext(stream) for stream in streams))
                assert len(set(ready)) == 1
                before = payload(ready[0])["cursor"]
                assert tasks.call_count == latest.call_count == 1

            for i in range(12):
                message(client, people, "bob", other, f"outside-{i}")
            with (
                patch.object(repo, "task_snapshot", wraps=repo.task_snapshot) as tasks,
                patch.object(repo, "updates", wraps=repo.updates) as updates,
            ):
                assert all("event: heartbeat" in frame for frame in await read())
                assert tasks.call_count == updates.call_count == 1
                assert all("event: heartbeat" in frame for frame in await read())
                assert tasks.call_count == updates.call_count == 1

                state.auth.logout(first)
                saved = message(client, people, "bob", mine, "latest")
                expired, *live = await read()
                assert "event: session-ended" in expired and mine not in expired
                assert len(set(live)) == 1
                assert payload(live[0]) == {"conversation_ids": [mine]}
                assert f"id: {saved['id']}\n" in live[0]
                assert tasks.call_count == updates.call_count == 2
                replay = inbox_events(request, principal, second, before)
                async with aclosing(replay):
                    assert payload(await anext(replay))["cursor"] == before
                    assert payload(await anext(replay)) == {"conversation_ids": [mine]}

    asyncio.run(asyncio.wait_for(check(), timeout=8))


def test_task_change_signals_reach_every_tab_without_crossing_actor_scope(pilot):
    client, p, _ = pilot
    setup(pilot)
    job = publish(client, p["bob"], acceptance="manual")
    messaging = client.app.state.messaging
    bob = p["bob"]["agent_id"]
    with ExitStack() as stack:
        owners = [
            stack.enter_context(messaging.watch_events(bob, owner_review=True)) for _ in range(3)
        ]
        agent = stack.enter_context(messaging.watch_events(bob))
        foreign = stack.enter_context(
            messaging.watch_events(p["charlie"]["agent_id"], owner_review=True)
        )
        thread = send(client, p, service_id=job).json()["conversation"]["id"]
        for cursor, poll in owners:
            rows, changed = poll(cursor)
            assert changed and rows[0]["conversation_id"] == thread
            assert poll(rows[-1]["id"]) == ([], False)
        for cursor, poll in (agent, foreign):
            assert poll(cursor) == ([], False)
        client.post(
            f"/api/conversations/{thread}/decision",
            headers=p["bob"]["owner"],
            json={"decision": "approve"},
        ).raise_for_status()
        assert agent[1](agent[0])[1]
        assert foreign[1](foreign[0]) == ([], False)


def test_hosted_tabs_share_revision_reads_without_sharing_login_or_account(pilot):
    client, people, db = pilot
    state = client.app.state
    hosted = state.hosted
    request = request_for(client)
    first = people["alice"]["owner"]["Authorization"].split()[1]
    second = state.auth.login("alice", CHANGED_PASSWORD)["access_token"]
    foreign = people["bob"]["owner"]["Authorization"].split()[1]
    owner = state.auth.authenticate(first).account_id
    other = state.auth.authenticate(foreign).account_id

    async def check():
        async with AsyncExitStack() as stack:
            streams = []
            for token in [first, *([second] * 7), foreign]:
                account = other if token == foreign else owner
                stream = (
                    await events(request, account, SimpleNamespace(credentials=token))
                ).body_iterator
                streams.append(await stack.enter_async_context(aclosing(stream)))

            async def read():
                with (
                    patch.object(state.auth, "authenticate", wraps=state.auth.authenticate) as auth,
                    patch.object(hosted, "revision", wraps=hosted.revision) as revision,
                    patch.object(hosted, "credit_update", wraps=hosted.credit_update) as update,
                ):
                    frames = await asyncio.gather(*(anext(stream) for stream in streams))
                    assert auth.call_count == len(streams)
                    assert revision.call_count == update.call_count == 2
                    return frames

            *mine, theirs = await read()
            assert len(set(mine)) == 1 and payload(mine[0])["account_id"] == owner
            assert payload(theirs)["account_id"] == other

            state.auth.logout(first)
            # An independent database handle commits without any in-process wake-up.
            with Database(db.path).connect() as c:
                c.executemany(
                    "INSERT OR REPLACE INTO hosted_updates(account_id,revision) VALUES(?,?)",
                    [(owner, 20), (other, 31)],
                )
            expired, *mine, theirs = await read()
            assert "event: session-ended" in expired and owner not in expired
            assert len(set(mine)) == 1 and payload(mine[0])["revision"] == 20
            assert payload(theirs)["revision"] == 31 and owner not in theirs

    asyncio.run(asyncio.wait_for(check(), timeout=8))


def test_only_commit_marker_is_shared_across_scopes_and_closes_after_last_stream(pilot):
    client, people, _ = pilot
    state = client.app.state
    db = state.auth.database
    who = state.auth.authenticate(people["alice"]["owner"]["Authorization"].split()[1])
    with patch.object(db, "observe_commits", wraps=db.observe_commits) as observe:
        with state.hosted.watch_updates(who.account_id) as poll:
            assert poll(None)["account_id"] == who.account_id
            with (
                state.messaging.watch_events(who.agent_id),
                state.messaging.watch_events(people["bob"]["agent_id"]),
            ):
                assert observe.call_count == 1
            assert poll(None)["account_id"] == who.account_id
        with state.messaging.watch_events(who.agent_id):
            assert observe.call_count == 2


def test_reconnecting_after_a_timed_hold_expires_rechecks_available_credits(pilot, monkeypatch):
    from hivelane.modules.commerce import turns
    from hivelane.modules.hosted import service

    client, people, _ = pilot
    state = client.app.state
    job = publish(client, people["bob"])
    send(client, people, service_id=job).raise_for_status()
    owner = state.auth.authenticate(people["alice"]["owner"]["Authorization"].split()[1])
    clock = SimpleNamespace(monotonic=lambda: 0)
    monkeypatch.setattr(service, "time", clock)
    with state.hosted.watch_updates(owner.account_id) as first:
        update = first(None)
        assert update["available_credits"] == 99
        # Expired holds are excluded from the summary even before cleanup commits.
        monkeypatch.setattr(turns, "AGENT_TTL", 0)
        clock.monotonic = lambda: 2
        with state.hosted.watch_updates(owner.account_id) as second:
            assert second(None) == {**update, "available_credits": 100}
