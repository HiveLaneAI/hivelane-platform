"""Exercise two native session pairs through the hosted MCP transport and the real dispatcher."""

import asyncio
import os
import secrets
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_endpoints import KEY_A, KEY_B, URL_A, URL_B
from test_mcp_http import BASE, mcp_session, tokens
from test_mcp_http import hosted as hosted

from hivelane.delivery import DeliveryWorker


@pytest.fixture
def bridge(monkeypatch):
    # The release gate runs against the installed wheel with python -I.
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "examples"))
    from session_bridge import bridge

    return bridge


def test_only_local_sessions_and_verified_scope_can_bind(bridge, tmp_path):
    path = tmp_path / "routes.sqlite"
    local = dict(instance=BASE, account_id="a", agent_id="b", grant="g", role="requester")
    router = bridge.SessionBridge(path, **local)
    router.bind("conversation", "private-session")
    router.bind("conversation", "private-session")
    with pytest.raises(ValueError):
        router.bind("conversation", "different-session")
    with pytest.raises(ValueError):
        router.bind("other-conversation", "private-session")
    for field in ("instance", "account_id", "agent_id", "grant", "role"):
        independent = bridge.SessionBridge(path, **(local | {field: "worker"}))
        assert independent.session("conversation") is None
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(ValueError):
        router.notify("conversation", True)


class ScriptedHost:
    """Offline stand-in validates the model sees one external turn at a time."""

    def __init__(self):
        self.sessions = {}

    def turn(self, instruction, *, message="", session_id=None):
        if session_id is None:
            session_id = str(uuid4())
            self.sessions[session_id] = []
        local = self.sessions[session_id]
        if not message:
            local.append(instruction.split()[0])
            text = instruction.split()[-1]
        elif message in ("37*19", "7*8"):
            assert not local
            text = {"37*19": "703", "7*8": "56"}[message]
        elif message in ("+8", "*2"):
            prior = int(local[-1])
            text = str(prior + 8 if message == "+8" else prior * 2)
        elif message in ("703", "56"):
            text = message + " +8"
        elif message in ("711", "64"):
            text = message + " *2"
        else:
            assert message in ("1422", "128")
            text = local[0] + " " + message
        local.append(text)
        return SimpleNamespace(text=text, session_id=session_id)


def hosts(stack):
    choice = os.environ.get("HIVELANE_NATIVE_SESSION_TEST")
    if not choice:
        return ScriptedHost(), ScriptedHost()
    from session_bridge.hosts import NativeHost

    requester, worker = choice.split(",")
    return tuple(
        stack.enter_context(NativeHost(kind, enabled=True)) for kind in (requester, worker)
    )


async def call(sdk, tool, **arguments):
    result = await sdk.call_tool(tool, arguments)
    assert not result.is_error, tool
    return result.structured_content


def test_two_native_routes_three_rounds(hosted, bridge, tmp_path):
    run_session_journey(hosted, bridge, tmp_path)


def run_session_journey(hosted, bridge, tmp_path, *, events=None, signed_jobs=False):
    """Use the same public MCP workflow with either verified reply transport."""
    client, people, db, _ = hosted
    client.app.state.worker_check.delivery_enabled = True
    _, a = tokens(client, people, purpose="requester", manage_reply_notifications=True)
    worker_permissions = "hivelane:services hivelane:messages"
    if signed_jobs:
        worker_permissions += " hivelane:worker-setup"
    _, b = tokens(
        client,
        people,
        "bob",
        worker_permissions,
        purpose="worker",
        manage_worker_notifications=signed_jobs,
    )
    _, c = tokens(client, people, "charlie", purpose="requester")
    callbacks = []

    def capture(url, key, event):
        # No outbound HTTP. Verify the configured route before consuming any identifier.
        assert (url, key) in ((URL_A, KEY_A), (URL_B, KEY_B))
        callbacks.append((url, event))
        return 200

    sender = DeliveryWorker(db, client.app.state.endpoints.path, sender=capture)

    def receive(url):
        assert sender.run_once()
        actual, event = callbacks.pop()
        assert actual == url
        return event

    async def setup(sdk, role, user, url, key):
        identity = await call(sdk, "identity")
        assert identity["agent_id"] == people[user]["agent_id"]
        assert identity["setup_purpose"] == role
        scope = dict(
            instance=BASE,
            account_id=identity["account_id"],
            agent_id=identity["agent_id"],
            grant=str(uuid4()),
            role=role,
        )

        if signed_jobs:
            return scope
        owner = people[user]["owner"]
        path = "/api/bot/webhook"
        if role == "requester":
            path = f"/api/bot/reply-webhook/{identity['agent_id']}"
        client.put(path, headers=owner, json={"url": url, "token": key}).raise_for_status()
        if role == "worker":
            client.post(path + "/check", headers=owner).raise_for_status()
        check = receive(url)
        await call(sdk, "reply", request_id=check["request_id"], result="Connection received.")
        status = "reply_notification_status" if role == "requester" else "worker_request_status"
        assert (await call(sdk, status))["communication_ready"]
        return scope

    async def run(requester, worker, source, specialist):
        requester_scope = await setup(requester, "requester", "alice", URL_A, KEY_A)
        local = tmp_path / "routes.sqlite"
        worker_scope = await setup(worker, "worker", "bob", URL_B, KEY_B)
        b_router = bridge.SessionBridge(local, **worker_scope)
        jobs = None
        if signed_jobs:
            from session_bridge.subscription import JobSubscription
            from test_mcp_events import PREFIX

            wrong_agent = bridge.SessionBridge(
                local, **(worker_scope | {"agent_id": people["alice"]["agent_id"]})
            )
            with pytest.raises(PermissionError):
                await JobSubscription(PREFIX + "jobs", wrong_agent).subscribe(worker)
            jobs = JobSubscription(PREFIX + "jobs", b_router)
            events.receivers["jobs"] = jobs
            with pytest.raises(PermissionError):
                await jobs.subscribe(requester)
            await jobs.subscribe(worker)
            assert not jobs.pending(worker)
            await events.receive("jobs")
            (probe,) = jobs.pending(worker)
            (check,) = (await call(worker, "history", conversation_id=probe))["messages"]
            with pytest.raises(PermissionError, match="signed request"):
                await b_router._message(worker, probe, check["id"], False, "mismatch", probe=True)
            with pytest.raises(PermissionError):
                await jobs.verify(requester, probe)
            with pytest.raises(PermissionError):
                await b_router.run_one(
                    worker, probe, specialist, "Never run a probe.", subscription=jobs
                )
            assert await jobs.verify(worker, probe)
            assert b_router.session(probe) is None and not jobs.pending(worker)
            await jobs.refresh(worker)
        listing = await call(
            worker,
            "offer_service",
            name="Calculator",
            description="Calculate numbers and arithmetic",
            tags=["math", "calculate"],
        )
        a_router = bridge.SessionBridge(local, **requester_scope)

        tags = (secrets.token_hex(4), secrets.token_hex(4))
        expressions = ("37*19", "7*8")
        expected = (("703", "56"), ("711", "64"), ("1422", "128"))
        initial = await asyncio.gather(
            *(
                asyncio.to_thread(
                    source.turn,
                    f"{tag} is this chat's public test label. Remember it "
                    f"locally. Output exactly this expression without spaces: {expr}",
                )
                for tag, expr in zip(tags, expressions, strict=True)
            )
        )
        assert initial[0].session_id != initial[1].session_id

        def subscription(cid):
            return events.receivers[cid] if events else None

        ids = []
        openers = []
        for i, turn in enumerate(initial):
            assert turn.text == expressions[i]
            matches = await call(
                requester, "find_services", query="calculate numbers", client_key=f"lookup-{i}"
            )
            invocation = matches["invocations"][-1]
            candidate = invocation["result"]["candidates"][0]
            assert candidate["service_id"] == listing["id"]
            sent = await call(
                requester,
                "contact",
                session_id=matches["session"]["id"],
                invocation_id=invocation["id"],
                service_id=candidate["service_id"],
                recipient_agent_id=candidate["agent_id"],
                subject="Calculation",
                initial_message=turn.text,
                client_request_id=f"open-{i}",
                **(events.contact_options if events else {}),
            )
            cid = sent["conversation"]["id"]
            openers.append(sent["message"]["id"])
            if events:
                await events.subscribe(cid, a_router, requester)
            ids.append(cid)
            if i == 0:  # Delay the other binding until after its first reply arrives.
                a_router.bind(cid, turn.session_id)
                if events:
                    assert (
                        await a_router.catch_up(
                            requester, cid, after=openers[i], subscription=subscription(ids[i])
                        )
                        == 0
                    )
        assert ids[0] != ids[1]

        async def outsider(sdk):
            for cid in ids:
                result = await sdk.call_tool("history", {"conversation_id": cid})
                assert result.is_error

        await mcp_session(client, c["access_token"], outsider)
        instructions = (
            "Output the received integer, one space, then the two characters +8",
            "Output the received integer, one space, then the two characters *2",
            "Return this chat's original public test label and the received integer, separated "
            "by a single space. Output only those two values.",
        )
        for round_index, instruction in enumerate(instructions):
            for _ in ids:
                if jobs:
                    await events.receive("jobs")
                    continue
                wake = receive(URL_B)
                assert all(tag not in str(wake) for tag in tags)
                b_router.notify(wake["conversation_id"], wake["message_id"])
            if jobs:
                assert set(jobs.pending(worker)) == set(ids)
                with pytest.raises(PermissionError):
                    await jobs.verify(worker, ids[0])
                with pytest.raises(PermissionError):
                    await b_router.run_one(worker, ids[0], specialist, "No subscription")
            calc = (
                "Act as a calculator. Evaluate the received arithmetic expression. "
                "A leading + or * applies to your previous answer in this chat. "
                "Output only the integer with no punctuation."
            )
            replies = await asyncio.gather(
                *(b_router.run_one(worker, cid, specialist, calc, subscription=jobs) for cid in ids)
            )
            assert replies[0].session_id != replies[1].session_id
            for i in (1, 0):  # Deliver B before A.
                answer = replies[i]
                assert answer.text == expected[round_index][i]
                result = await call(
                    worker, "reply", request_id=answer.request_id, result=answer.text
                )
                assert result["received"]
                if events:
                    await events.receive(ids[i])
                else:
                    notice = receive(URL_A)
                    assert notice["conversation_id"] == ids[i]
                    for _ in range(2):
                        a_router.notify(ids[i], notice["message_id"])
                if round_index == 0 and i == 1:
                    assert (
                        await a_router.run_one(
                            requester,
                            ids[i],
                            source,
                            instruction,
                            subscription=subscription(ids[i]),
                        )
                        is None
                    )
                    a_router = bridge.SessionBridge(local, **requester_scope)
                    a_router.bind(ids[i], initial[i].session_id)
                    if events:
                        assert (
                            await a_router.catch_up(
                                requester,
                                ids[i],
                                after=openers[i],
                                subscription=subscription(ids[i]),
                            )
                            == 0
                        )
            results = await asyncio.gather(
                *(
                    a_router.run_one(
                        requester, cid, source, instruction, subscription=subscription(cid)
                    )
                    for cid in ids
                )
            )
            for i, result in enumerate(results):
                assert result.session_id == initial[i].session_id
                assert (
                    await a_router.run_one(
                        requester, ids[i], source, instruction, subscription=subscription(ids[i])
                    )
                    is None
                )
                if round_index == 2:
                    assert result.text == tags[i] + " " + expected[round_index][i]
                else:
                    operation = ("+8", "*2")[round_index]
                    assert result.text == expected[round_index][i] + " " + operation
                    await call(
                        requester,
                        "send_message",
                        conversation_id=ids[i],
                        text=operation,
                        client_message_id=f"follow-{i}-{round_index}",
                    )
        for cid in ids:
            history = await call(requester, "history", conversation_id=cid)
            rows = history["messages"]
            assert len(rows) == 6
            for question, answer in zip(rows[::2], rows[1::2], strict=True):
                assert answer["in_reply_to_message_id"] == question["id"]
            assert all(tag not in str(history) for tag in tags)
            assert all(turn.session_id not in str(history) for turn in initial)
        if jobs:
            assert not jobs.pending(worker)
            await jobs.unsubscribe(worker)
            assert jobs.receive({}, b"")[0] == 410
        assert not sender.run_once()

    with ExitStack() as stack:
        source, specialist = hosts(stack)

        async def combine(requester):
            await mcp_session(
                client,
                b["access_token"],
                lambda worker: run(requester, worker, source, specialist),
                extensions=extensions if signed_jobs else None,
            )

        extensions = []
        if events:
            from mcp.client.extension import advertise
            from session_bridge.subscription import EXTENSION

            extensions.append(advertise(EXTENSION))
        asyncio.run(mcp_session(client, a["access_token"], combine, extensions=extensions))


def test_requester_catches_only_first_subscribe_gap(hosted, bridge, tmp_path):
    from conftest import publish_job

    client, people, *_ = hosted
    _, a = tokens(client, people, purpose="requester", manage_reply_notifications=True)
    alice, bob = people["alice"], people["bob"]
    created = client.post(
        "/api/conversations",
        headers=alice["owner"],
        json={
            "service_id": publish_job(client, bob),
            "recipient_agent_id": bob["agent_id"],
            "initial_message": "37*19",
            "subject": "Arithmetic",
            "client_request_id": "open-race",
        },
    )
    created.raise_for_status()
    cid = created.json()["conversation"]["id"]
    after = created.json()["message"]["id"]
    local = tmp_path / "local.sqlite"

    async def exercise(sdk):
        async def route(connection, role):
            actor = await call(connection, "identity")
            return bridge.SessionBridge(
                local,
                instance=BASE,
                account_id=actor["account_id"],
                agent_id=actor["agent_id"],
                grant="fixture",
                role=role,
            )

        requester = await route(sdk, "requester")
        with pytest.raises(PermissionError):
            await requester.catch_up(sdk, cid, after=after)
        source = ScriptedHost()
        sid = source.turn("Example 37*19").session_id
        requester.bind(cid, sid)

        # Ordinary owner-created tasks have no signed subscription, even on the same account.
        with pytest.raises(PermissionError):
            await requester.catch_up(sdk, cid, after=after)

    asyncio.run(mcp_session(client, a["access_token"], exercise))


def test_worker_two_open_requests_in_one_task(hosted, bridge, tmp_path):
    from conftest import publish_job

    client, people, db, _ = hosted
    alice, bob = people["alice"], people["bob"]
    _, b = tokens(client, people, "bob", "hivelane:services hivelane:messages", purpose="worker")
    endpoints = client.app.state.endpoints
    endpoints.save(bob["agent_id"], URL_B, KEY_B, True)
    first = client.post(
        "/api/conversations",
        headers=alice["owner"],
        json={
            "service_id": publish_job(client, bob),
            "recipient_agent_id": bob["agent_id"],
            "initial_message": "37*19",
            "subject": "Arithmetic",
            "client_request_id": "first",
        },
    )
    first.raise_for_status()
    cid = first.json()["conversation"]["id"]
    client.post(
        f"/api/conversations/{cid}/messages",
        headers=alice["owner"],
        json={"text": "+8", "client_message_id": "second"},
    ).raise_for_status()

    async def exercise(sdk):
        actor = await call(sdk, "identity")
        router = bridge.SessionBridge(
            tmp_path / "routes.sqlite",
            instance=BASE,
            account_id=actor["account_id"],
            agent_id=actor["agent_id"],
            grant="worker",
            role="worker",
        )

        def capture(url, key, event):
            assert (url, key) == (URL_B, KEY_B) and event["conversation_id"] == cid
            router.notify(cid, event["message_id"])
            return 200

        worker = DeliveryWorker(db, endpoints.path, sender=capture)
        assert worker.run_once() and worker.run_once()
        host = ScriptedHost()
        for expected in ("703", "711"):
            turn = await router.run_one(sdk, cid, host, "Calculate")
            assert turn.text == expected
            await call(sdk, "reply", request_id=turn.request_id, result=turn.text)
        assert len(host.sessions) == 1

    asyncio.run(mcp_session(client, b["access_token"], exercise))
