"""OAuth MCP buyers share Web tasks, without ambient access to the owner's wallet."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_browser_sessions import BROWSER, browser_login
from test_hosted import OFFER, ROOT, SECRET, act, order, publish, until, workspace
from test_mcp_http import BASE, PASSWORD, mcp_session, tokens
from test_mcp_http import hosted as hosted

from hivelane.bootstrap import create_app
from hivelane.modules.hosted import runner


@pytest.fixture
def buyers(hosted, monkeypatch):
    _, people, db, settings = hosted
    replies = iter(
        [
            ("question", "Which payment channel?"),
            ("delivery", "Use an idempotency key for each checkout."),
            ("delivery", "Persist that key before the first retry."),
        ]
    )
    monkeypatch.setattr(runner, "generate", lambda *args: next(replies))
    config = replace(
        settings,
        hosted_skill_key=Fernet.generate_key().decode(),
        hosted_model="private",
        hosted_model_label="Public Max",
        hosted_harness_label="Runner",
    )
    with TestClient(create_app(config), base_url=BASE) as client:

        def web(name):
            browser = TestClient(client.app, base_url=BASE, headers=BROWSER)
            # Keep the application lifespan portal available for concurrent SSE requests.
            browser.lifespan_client = client
            browser_login(browser, name, PASSWORD).raise_for_status()
            browser.headers["X-Hivelane-Account"] = browser.get("/api/me").json()["account_id"]
            return browser

        def connect(name="alice", **kwargs):
            return tokens(client, people, name, **kwargs)[1]["access_token"]

        def call(token, name, denied=False, **params):
            async def use(sdk):
                return await sdk.call_tool(name, params)

            result = asyncio.run(mcp_session(client, token, use))
            assert bool(result.is_error) == denied, result
            if not denied:
                assert SECRET not in str(result)
                return result.structured_content

        owner, seller, stranger = map(web, people)
        skill = publish(seller)
        agent = connect(purpose="requester")
        call(agent, "identity")
        (listing,) = call(agent, "find_hosted_services")["services"]
        brief = dict(
            service_id=skill,
            quote=listing["quote"],
            price=listing["price"],
            body="Check payment retries",
            client_key="initial",
        )
        yield owner, seller, stranger, agent, brief, call, connect, db


def decide(owner, draft, action="approve"):
    return owner.post(ROOT + "/requests/" + draft["request_id"], json={"action": action})


def test_hosted_order_through_review(buyers, monkeypatch):
    owner, seller, stranger, agent, brief, call, connect, db = buyers

    async def catalog(sdk):
        return {t.name: t for t in (await sdk.list_tools()).tools}

    tools = asyncio.run(mcp_session(owner.lifespan_client, agent, catalog))
    status = tools["hosted_request_status"]
    task = tools["hosted_task"]
    assert "wait_seconds" not in status.description
    assert "wait_seconds" not in status.input_schema["properties"]
    assert "wait_seconds" in task.input_schema["properties"]
    assert "wait_seconds=15" in task.description and "10 minutes" in task.description
    assert task.description.index("wait_seconds=0") < task.description.index("wait_seconds=15")
    draft = call(agent, "prepare_hosted_request", **brief)
    rid = draft["request_id"]
    assert draft["status"] == "pending" and draft["task_id"] is None
    assert draft["confirmation_url"] == BASE + "/app#hosted-request/" + rid
    assert call(agent, "prepare_hosted_request", **brief) == draft
    call(agent, "prepare_hosted_request", denied=True, **{**brief, "body": "changed"})
    assert workspace(owner)["wallet"]["held"] == 0
    path = ROOT + "/requests/" + rid
    screen = owner.get(path).json()
    assert screen["connection_ref"] == draft["connection_ref"]
    assert screen["client_name"] == "Synthetic MCP host"
    assert screen["price"] == 1 and screen["body"] == brief["body"]
    assert screen["runtime"]["model"] == "Public Max"
    assert stranger.get(path).status_code == decide(stranger, draft).status_code == 404
    assert decide(owner, draft).json()["status"] == "approved"
    result = call(agent, "hosted_request_status", request_id=rid)
    job = result["task_id"]
    assert job and result["status"] == "approved"
    assert decide(owner, draft).json()["task_id"] == job
    assert workspace(owner)["wallet"]["held"] == 1
    assert call(agent, "hosted_task", task_id=job) == owner.get(ROOT + "/tasks/" + job).json()
    from hivelane.adapters.mcp import waiting

    delays = []

    async def pause(seconds):
        delays.append(seconds)

    monkeypatch.setattr(waiting, "sleep", pause)
    assert call(agent, "hosted_task", task_id=job, wait_seconds=15)["status"] == "requested"
    assert delays == [15]
    call(agent, "review_hosted_task", denied=True, task_id=job, client_key="feedback", stars=4)
    act(seller, job, "approve").raise_for_status()
    for i, (state, action, body) in enumerate(
        [
            ("needs_input", "reply", "Credit card"),
            ("delivered", "revise", "Specify when to persist the key"),
        ]
    ):
        expected = until(owner, job, state)
        task = call(agent, "hosted_task", task_id=job, wait_seconds=15)
        assert delays == [15]
        assert task == expected
        assert workspace(owner)["wallet"]["available"] == 100 - i
        message = dict(
            task_id=job, action=action, body=body, version=task["version"], client_key=action
        )
        draft = call(agent, "prepare_hosted_message", **message)
        assert draft["price"] == 1 and draft["action"] == action
        assert workspace(owner)["wallet"]["held"] == 0
        assert decide(owner, draft).json()["task_id"] == job
        assert call(agent, "prepare_hosted_message", **message)["status"] == "approved"
    final = until(owner, job, "delivered")
    assert len(final["messages"]) == 6
    accept = dict(task_id=job, action="accept", version=final["version"], client_key="accept")
    for _ in range(2):
        assert call(agent, "hosted_task_action", **accept)["status"] == "completed"
    assert workspace(owner)["wallet"]["available"] == 98
    assert call(agent, "prepare_hosted_request", **brief)["task_id"] == job
    review_path = ROOT + "/skills/" + brief["service_id"] + "/reviews"
    for stars in [3, 5]:
        review = call(
            agent,
            "review_hosted_task",
            task_id=job,
            client_key=f"review-{stars}",
            stars=stars,
            comment="Useful",
        )
        assert review == owner.get(review_path).json()
        assert review["specialist"]["rating"] == stars and review["accepted_count"] == 1
    for _ in range(2):
        assert not call(agent, "withdraw_hosted_review", client_key="withdraw", task_id=job)[
            "reviews"
        ]
    assert not call(
        agent, "review_hosted_task", task_id=job, client_key="review-3", stars=3, comment="Useful"
    )["reviews"]


def test_only_confirmed_connection_can_act(buyers):
    owner, seller, stranger, agent, brief, call, connect, db = buyers
    readonly = connect(scope="hivelane:discover")
    messages = connect(scope="hivelane:messages")
    other = connect()
    call(other, "prepare_hosted_request", denied=True, **brief)
    for token in (readonly, messages, other):
        call(token, "identity")
    for token in (readonly, messages):
        call(token, "prepare_hosted_request", denied=True, **brief)
    call(agent, "prepare_hosted_request", denied=True, **{**brief, "price": 2})
    call(agent, "prepare_hosted_request", denied=True, **{**brief, "quote": "stale"})
    draft = call(agent, "prepare_hosted_request", **brief)
    path = ROOT + "/requests/" + draft["request_id"]
    for headers in (
        {"Authorization": "Bearer " + agent},
        {"X-Hivelane-Account": stranger.headers["X-Hivelane-Account"]},
        {"X-Hivelane-Actor": "personal"},
    ):
        assert owner.post(path, json={"action": "approve"}, headers=headers).status_code in (
            401,
            403,
            409,
        )
    assert owner.post(path, json={"action": "approve", "body": "changed"}).status_code == 422
    assert owner.post(ROOT + "/buyer/requests", json=brief).status_code in (403, 409)
    assert owner.get(path).headers["cache-control"] == "no-store"
    # A Web receipt with the same client key cannot be used to acquire another order.
    web = order(owner, brief["service_id"], key=brief["client_key"]).json()["id"]
    call(agent, "hosted_task", denied=True, task_id=web)
    act(owner, web, "cancel").raise_for_status()
    job = decide(owner, draft).json()["task_id"]
    assert job != web
    for token in (other, connect("bob"), connect("charlie")):
        call(token, "identity")
        call(token, "hosted_request_status", denied=True, request_id=draft["request_id"])
        call(token, "hosted_task", denied=True, task_id=job)
        call(
            token,
            "hosted_task_action",
            denied=True,
            task_id=job,
            action="cancel",
            client_key="cancel",
            version=1,
        )
        call(token, "review_hosted_task", denied=True, task_id=job, client_key="feedback", stars=5)
    for action in ("approve", "reply", "revise"):
        call(
            agent,
            "hosted_task_action",
            denied=True,
            task_id=job,
            action=action,
            client_key="wrong",
            version=1,
        )
    assert workspace(owner)["wallet"]["held"] == 1
    assert (
        call(
            agent,
            "hosted_task_action",
            task_id=job,
            action="cancel",
            client_key="cancel",
            version=1,
        )["status"]
        == "cancelled"
    )
    assert workspace(owner)["wallet"]["available"] == 100


def test_expiry_rejection_revocation_and_changed_audience(buyers):
    owner, seller, _, agent, brief, call, _, db = buyers

    def prepare(key):
        return call(agent, "prepare_hosted_request", **{**brief, "client_key": key})

    expired, rejected, revoked, hidden = [prepare(k) for k in ("e", "r", "x", "h")]
    with db.connect() as c:
        assert all(
            brief["body"].encode() not in r[0]
            for r in c.execute("SELECT sealed FROM hosted_requests")
        )
        c.execute("UPDATE hosted_requests SET expires_at=0 WHERE id=?", (expired["request_id"],))
    assert decide(owner, expired).json()["status"] == "expired"
    assert decide(owner, rejected, "reject").json()["status"] == "rejected"
    assert decide(owner, rejected).json()["status"] == "rejected"
    seller.put(
        ROOT + "/skills/" + brief["service_id"],
        json={**OFFER, "title": "New private title", "audience": "friends"},
    ).raise_for_status()
    assert "New private title" not in owner.get(ROOT + "/requests/" + hidden["request_id"]).text
    assert decide(owner, hidden).json()["status"] == "rejected"
    call(agent, "prepare_hosted_request", denied=True, **brief)
    owner.app.state.oauth.revoke_token(agent)
    assert decide(owner, revoked).json()["status"] == "rejected"
    assert not workspace(owner)["tasks"]
    assert workspace(owner)["wallet"]["available"] == 100
    with db.connect() as c:
        assert c.execute("SELECT count(sealed) FROM hosted_requests").fetchone()[0] == 0


def test_parallel_approval_and_stale_reply(buyers):
    owner, seller, _, agent, brief, call, _, db = buyers
    draft = call(agent, "prepare_hosted_request", **brief)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: decide(owner, draft).json(), range(4)))
    (job,) = {r["task_id"] for r in results}
    assert len(workspace(owner)["tasks"]) == 1
    assert workspace(owner)["wallet"]["held"] == 1
    act(seller, job, "approve").raise_for_status()
    version = until(owner, job, "needs_input")["version"]
    params = dict(task_id=job, action="reply", version=version, body="card")
    a, b = [call(agent, "prepare_hosted_message", client_key=k, **params) for k in ("r1", "r2")]
    assert decide(owner, a).json()["status"] == "approved"
    assert decide(owner, b).status_code == 409
    assert owner.get(ROOT + "/requests/" + b["request_id"]).json()["status"] == "rejected"
    final = until(owner, job, "delivered")
    assert final["billing"]["turns"] == 1
    assert len(final["messages"]) == 4
    call(
        agent,
        "hosted_task_action",
        task_id=job,
        action="accept",
        version=final["version"],
        client_key="accept",
    )
    call(agent, "review_hosted_task", task_id=job, client_key="feedback", stars=4)
    path = ROOT + "/skills/" + brief["service_id"] + "/review"
    owner.put(path, json={"stars": 5, "comment": "Owner edit"}).raise_for_status()
    call(agent, "review_hosted_task", denied=True, task_id=job, client_key="feedback", stars=1)
    call(agent, "withdraw_hosted_review", denied=True, client_key="withdraw", task_id=job)
    after_edit = call(agent, "hosted_task", task_id=job)
    assert after_edit["eligible_for_service_review"] and not after_edit["can_review_via_agent"]
    assert after_edit["agent_review_blocked_by"] == "manage_review_in_web"
    assert owner.get(path + "s").json()["my_review"]["comment"] == "Owner edit"
    owner.delete(path).raise_for_status()
    call(agent, "review_hosted_task", denied=True, task_id=job, client_key="feedback", stars=4)
    assert not owner.get(path + "s").json()["reviews"]


def test_revoke_during_availability_check(buyers, monkeypatch):
    owner, _, _, agent, brief, call, _, _ = buyers

    def revoke(*args):
        owner.app.state.oauth.revoke_token(agent)
        return None

    monkeypatch.setattr(owner.app.state.hosted, "probe", revoke)
    call(agent, "find_hosted_services", service_id=brief["service_id"], denied=True)
