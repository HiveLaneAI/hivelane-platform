"""Real MCP SDK HTTP traffic plus browser consent, tenant isolation and OAuth replay checks."""

import asyncio
import base64
import hashlib
import json
import re
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import publish_job
from fastapi.testclient import TestClient

pytest.importorskip("mcp")
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from hivelane.bootstrap import create_app
from hivelane.config import Settings
from hivelane.db import Database
from hivelane.security import token_digest

BASE = "https://hivelane.test"
RESOURCE = BASE + "/mcp"
CALLBACK = "https://client.example/callback"
PASSWORD = "synthetic-oauth-password"


@pytest.fixture
def hosted(tmp_path):
    settings = Settings(data_dir=tmp_path / "data", mcp_public_url=BASE)
    app = create_app(settings)
    with TestClient(app, base_url=BASE) as client:
        people = {}
        for username in ("alice", "bob", "charlie"):
            person = app.state.store.create_account(username, "initial-password", username)
            logged_in = app.state.auth.login(username, "initial-password")
            principal = app.state.auth.authenticate(logged_in["access_token"])
            owner = app.state.auth.change_password(principal, "initial-password", PASSWORD)
            people[username] = {
                **person,
                "owner": {"Authorization": "Bearer " + owner["access_token"]},
            }
        yield client, people, Database(settings.database_path), settings


def register(client, method="none", **extra):
    response = client.post(
        "/register",
        json={
            "redirect_uris": [CALLBACK],
            "client_name": "Synthetic MCP host",
            "token_endpoint_auth_method": method,
            "grant_types": ["authorization_code", "refresh_token"],
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def begin(client, registration, scope="hivelane:discover hivelane:messages", **overrides):
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    response = client.get(
        "/authorize",
        params={
            "client_id": registration["client_id"],
            "redirect_uri": CALLBACK,
            "response_type": "code",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **({"scope": scope} if scope is not None else {}),
            "state": "opaque-client-state",
            "resource": RESOURCE,
            **overrides,
        },
        follow_redirects=False,
    )
    assert response.status_code == 302, response.text
    assert response.headers["location"].startswith(BASE + "/oauth/consent?request=")
    page = client.get(response.headers["location"])
    assert page.status_code == 200, page.text
    request_id = re.search(r'data-request-id="([^"]+)"', page.text).group(1)
    csrf = re.search(r'data-csrf="([^"]+)"', page.text).group(1)
    return {"request_id": request_id, "csrf": csrf}, verifier


def approve(
    client, people, username, registration, scope="hivelane:discover hivelane:messages", **consent
):
    browser, verifier = begin(client, registration, scope)
    signed_in = client.post(
        "/oauth/login",
        headers={"Origin": BASE},
        json={
            **browser,
            "username": username,
            "password": PASSWORD,
        },
    )
    assert signed_in.status_code == 200, signed_in.text
    result = client.post(
        "/oauth/approve",
        headers={"Origin": BASE},
        json={
            **browser,
            "allow": True,
            "agent_id": people[username]["agent_id"],
            **consent,
        },
    )
    assert result.status_code == 200, result.text
    callback = urlsplit(result.json()["redirect_url"])
    values = parse_qs(callback.query)
    assert values["state"] == ["opaque-client-state"]
    return values["code"][0], verifier


def exchange(client, registration, code, verifier, **extra):
    data = {
        "grant_type": "authorization_code",
        "client_id": registration["client_id"],
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": CALLBACK,
        "resource": RESOURCE,
    }
    if registration.get("client_secret"):
        data["client_secret"] = registration["client_secret"]
    return client.post("/token", data={**data, **extra})


def tokens(
    client, people, username="alice", scope="hivelane:discover hivelane:messages", **consent
):
    registration = register(client, scope=scope)
    code, verifier = approve(client, people, username, registration, scope, **consent)
    response = exchange(client, registration, code, verifier)
    assert response.status_code == 200, response.text
    return registration, response.json()


async def mcp_session(client, token, callback, *, event_hooks=None, extensions=None):
    transport = httpx2.ASGITransport(app=client.app)
    async with httpx2.AsyncClient(
        transport=transport,
        base_url=BASE,
        headers={"Authorization": "Bearer " + token},
        event_hooks=event_hooks,
    ) as http:
        async with Client(
            streamable_http_client(RESOURCE, http_client=http), extensions=extensions
        ) as sdk:
            return await callback(sdk)


def test_metadata_pkce_audience_code_replay_and_hashed_credentials(hosted):
    client, people, db, _ = hosted
    metadata = client.get("/.well-known/oauth-authorization-server").json()
    assert metadata["authorization_endpoint"] == BASE + "/authorize"
    assert metadata["code_challenge_methods_supported"] == ["S256"]
    protected = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert protected["resource"] == RESOURCE
    assert protected["authorization_servers"] == [BASE]
    unauthorized = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert unauthorized.status_code == 401
    assert "oauth-protected-resource/mcp" in unauthorized.headers["WWW-Authenticate"]
    registration = register(client, "client_secret_post")
    assert (
        protected["scopes_supported"]
        == metadata["scopes_supported"]
        == registration["scope"].split()
    )
    assert set(metadata["scopes_supported"]) == {
        "hivelane:discover",
        "hivelane:messages",
        "hivelane:services",
        "hivelane:worker-setup",
    }
    code, verifier = approve(client, people, "alice", registration)
    assert exchange(client, registration, code, "wrong-verifier").status_code == 400
    assert (
        exchange(client, registration, code, verifier, resource=BASE + "/other").status_code == 400
    )
    assert (
        exchange(client, registration, code, verifier, redirect_uri=CALLBACK + "/other").status_code
        == 400
    )
    response = exchange(client, registration, code, verifier)
    assert response.status_code == 200, response.text
    issued = response.json()
    assert response.headers["Cache-Control"] == "no-store"
    assert exchange(client, registration, code, verifier).status_code == 400
    assert (
        client.get(
            "/api/me", headers={"Authorization": "Bearer " + issued["access_token"]}
        ).status_code
        == 401
    )
    with db.connect() as c:
        saved = c.execute(
            "SELECT * FROM oauth_clients WHERE id=?", (registration["client_id"],)
        ).fetchone()
        assert saved["secret_hash"] == token_digest(registration["client_secret"])
        assert registration["client_secret"] not in saved["metadata"]
        dump = "\n".join(c.iterdump())
        for raw in (
            code,
            issued["access_token"],
            issued["refresh_token"],
            registration["client_secret"],
        ):
            assert raw not in dump


def test_browser_consent_csrf_agent_ownership_and_denial(hosted):
    client, people, _, _ = hosted
    registration = register(client)
    browser, _ = begin(client, registration)
    payload = {**browser, "username": "alice", "password": PASSWORD}
    assert client.post("/oauth/login", json=payload).status_code == 403
    assert (
        client.post(
            "/oauth/login", headers={"Origin": BASE}, json={**payload, "csrf": "x" * 40}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/oauth/approve",
            headers={"Origin": BASE},
            json={**browser, "allow": True, "agent_id": people["alice"]["agent_id"]},
        ).status_code
        == 401
    )
    assert client.post("/oauth/login", headers={"Origin": BASE}, json=payload).status_code == 200
    wrong_agent = client.post(
        "/oauth/approve",
        headers={"Origin": BASE},
        json={**browser, "allow": True, "agent_id": people["bob"]["agent_id"]},
    )
    assert wrong_agent.status_code == 403
    denied = client.post(
        "/oauth/approve", headers={"Origin": BASE}, json={**browser, "allow": False}
    )
    assert denied.status_code == 200
    assert parse_qs(urlsplit(denied.json()["redirect_url"]).query)["error"] == ["access_denied"]
    assert client.post("/oauth/login", headers={"Origin": BASE}, json=payload).status_code == 403


def test_real_mcp_http_request_local_identity_scopes_and_membership(hosted):
    client, people, _, _ = hosted
    _, alice = tokens(client, people)
    _, bob = tokens(client, people, "bob", "hivelane:messages")
    _, charlie = tokens(client, people, "charlie")
    identifier = client.post(
        "/api/conversations",
        headers=people["alice"]["owner"],
        json={
            "recipient_agent_id": people["bob"]["agent_id"],
            "subject": "Private",
            "initial_message": "synthetic-private-content",
            "client_request_id": "private",
        },
    ).json()["conversation"]["id"]

    async def check_identity(sdk, username):
        result = await sdk.call_tool("identity", {})
        assert not result.is_error, result
        assert result.structured_content["agent_id"] == people[username]["agent_id"]
        history = await sdk.call_tool("history", {"conversation_id": identifier})
        if username == "charlie":
            assert history.is_error
            assert "synthetic-private-content" not in str(history)
        else:
            assert not history.is_error, history
            assert history.structured_content["messages"][0]["text"] == "synthetic-private-content"
        if username == "bob":
            blocked = await sdk.call_tool(
                "find_services", {"query": "test", "client_key": "blocked"}
            )
            assert blocked.is_error
        blocked = await sdk.call_tool(
            "offer_service", {"name": "Test", "description": "Test", "tags": []}
        )
        assert blocked.is_error

    async def run():
        await asyncio.gather(
            *[
                mcp_session(
                    client, issued["access_token"], lambda sdk, name=name: check_identity(sdk, name)
                )
                for name, issued in (("alice", alice), ("bob", bob), ("charlie", charlie))
            ]
        )

    asyncio.run(run())


@pytest.mark.parametrize("packed", [False, True], ids=["markdown", "zip"])
def test_hosted_services_discovery_is_read_only(hosted, packed, monkeypatch):
    from dataclasses import replace
    from uuid import uuid4

    from cryptography.fernet import Fernet
    from test_browser_sessions import BROWSER, browser_login
    from test_hosted import DOC, OFFER, ROOT, SECRET, archive, publish

    from hivelane.modules.commerce.credits import fund
    from hivelane.modules.hosted import fleet

    _, people, db, settings = hosted
    monkeypatch.setattr(fleet, "assign", lambda settings, identifier, **kwargs: "kiro-fixture")
    config = replace(
        settings,
        hosted_skill_key=Fernet.generate_key().decode(),
        hosted_fleet_url="http://127.0.0.1:18866",
        hosted_fleet_key="test" * 12,
    )
    with TestClient(create_app(config), base_url=BASE) as client:
        _, discover = tokens(client, people, scope="hivelane:discover")
        _, limited = tokens(client, people, scope="hivelane:messages hivelane:services")
        assert client.get(ROOT + "/search").status_code == 401

        async def find(sdk):
            tools = {tool.name: tool for tool in (await sdk.list_tools()).tools}
            assert tools["find_hosted_services"].annotations.read_only_hint
            return await sdk.call_tool("find_hosted_services", {})

        def lookup(grant):
            return asyncio.run(mcp_session(client, grant["access_token"], find))

        seller = TestClient(client.app, base_url=BASE, headers=BROWSER)
        browser_login(seller, "bob", PASSWORD).raise_for_status()
        seller.headers["X-Hivelane-Account"] = seller.get("/api/me").json()["account_id"]
        package = archive(
            [
                ("my/SKILL.md", b"Use the reference"),
                ("my/references/private.md", DOC),
                ("my/scripts/check.py", b"print(1)"),
            ]
        )
        file = (
            ("private.zip", package, "application/zip")
            if packed
            else ("SKILL.md", DOC, "text/markdown")
        )
        service = publish(seller, file=file)
        draft = seller.post(ROOT + "/skills", files={"file": file})
        draft.raise_for_status()
        (listing,) = client.get(ROOT + "/directory").json()["services"]
        assert listing["id"] == service
        assert set(listing) == {
            "id",
            "author",
            "title",
            "offer",
            "needs",
            "price",
            "quote",
            "runtime",
            "audience",
            "specialist",
            "accepted_count",
        }
        assert isinstance(listing["quote"], str) and listing["quote"]
        assert SECRET not in str(listing)
        assert lookup(limited).is_error
        result = lookup(discover)
        assert not result.is_error and result.structured_content == {"services": [listing]}
        assert SECRET not in str(result)
        assert "private.md" not in str(result) and "check.py" not in str(result)

        # Neither an Agent bearer nor a scoped OAuth grant inherits the active
        # browser session, even with the correct account header and enough credits.
        browser_login(client, "alice", PASSWORD).raise_for_status()
        account = client.get("/api/me", headers=BROWSER).json()["account_id"]
        owner = {**BROWSER, "X-Hivelane-Account": account}
        fund(db, account, "earned", listing["price"], "discovery")
        token = client.post("/api/auth/agent-token", headers=people["alice"]["owner"])
        token.raise_for_status()
        agent = {**owner, "Authorization": "Bearer " + token.json()["access_token"]}
        for headers in (owner, agent):
            assert client.get(ROOT + "/search", headers=headers).json() == result.structured_content
        order = {
            "service_id": service,
            "quote": listing["quote"],
            "price": listing["price"],
            "body": "Review this design",
            "client_key": str(uuid4()),
        }
        before = client.get(ROOT + "/workspace", headers=owner).json()
        assert before["wallet"]["available"] == 100 + listing["price"]
        oauth = {**owner, "Authorization": "Bearer " + discover["access_token"]}
        for headers, status in ((agent, 403), (oauth, 401)):
            assert client.get(ROOT + "/workspace", headers=headers).status_code == status
            assert client.post(ROOT + "/tasks", headers=headers, json=order).status_code == status
            files = {"file": file}
            assert client.post(ROOT + "/skills", headers=headers, files=files).status_code == status
        assert client.get(ROOT + "/workspace", headers=owner).json() == before

        created = client.post(ROOT + "/tasks", headers=owner, json=order)
        created.raise_for_status()
        path = ROOT + "/tasks/" + created.json()["id"]
        assert client.get(path, headers=agent).status_code == 403
        assert created.json()["version"] == 1
        cancel = {"action": "cancel", "client_key": str(uuid4()), "version": 1}
        assert client.post(path, headers=agent, json=cancel).status_code == 403
        assert (
            client.get(ROOT + "/workspace", headers=owner).json()["wallet"]["held"]
            == listing["price"]
        )
        client.post(path, headers=owner, json=cancel).raise_for_status()

        seller.put(
            ROOT + "/skills/" + service, json={**OFFER, "status": "paused"}
        ).raise_for_status()
        assert client.get(ROOT + "/directory").json() == {"services": []}
        assert lookup(discover).structured_content == {"services": []}


def test_refresh_rotation_replay_and_owner_revocation(hosted):
    client, people, _, _ = hosted
    registration, issued = tokens(client, people)
    original = issued["refresh_token"]
    body = {
        "grant_type": "refresh_token",
        "client_id": registration["client_id"],
        "refresh_token": original,
        "resource": RESOURCE,
    }
    refreshed = client.post("/token", data=body)
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["refresh_token"] != original
    replay = client.post("/token", data=body)
    assert replay.status_code == 400
    assert client.app.state.oauth.token(refreshed.json()["access_token"], "access") is None
    _, issued = tokens(client, people)
    connections = client.get("/api/auth/connections", headers=people["alice"]["owner"]).json()[
        "connections"
    ]
    grant = connections[0]["id"]
    assert (
        client.delete("/api/auth/connections/" + grant, headers=people["bob"]["owner"]).status_code
        == 404
    )
    assert (
        client.delete(
            "/api/auth/connections/" + grant, headers=people["alice"]["owner"]
        ).status_code
        == 200
    )
    assert client.app.state.oauth.token(issued["access_token"], "access") is None


def test_official_oauth_client_discovers_registers_authorizes_and_calls_mcp(hosted):
    from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
    from mcp.shared.auth import OAuthClientMetadata

    client, people, _, _ = hosted

    class Storage:
        token = None
        information = None

        async def get_tokens(self):
            return self.token

        async def set_tokens(self, value):
            self.token = value

        async def get_client_info(self):
            return self.information

        async def set_client_info(self, value):
            self.information = value

    callback = {}

    async def redirect(url):
        response = client.get(url, follow_redirects=False)
        assert response.status_code == 302
        page = client.get(response.headers["location"])
        browser = {
            "request_id": re.search(r'data-request-id="([^"]+)"', page.text).group(1),
            "csrf": re.search(r'data-csrf="([^"]+)"', page.text).group(1),
        }
        assert (
            client.post(
                "/oauth/login",
                headers={"Origin": BASE},
                json={
                    **browser,
                    "username": "alice",
                    "password": PASSWORD,
                },
            ).status_code
            == 200
        )
        approved = client.post(
            "/oauth/approve",
            headers={"Origin": BASE},
            json={
                **browser,
                "allow": True,
                "agent_id": people["alice"]["agent_id"],
                "purpose": "requester",
            },
        )
        assert approved.status_code == 200
        callback.update(parse_qs(urlsplit(approved.json()["redirect_url"]).query))

    async def complete():
        return AuthorizationCodeResult(code=callback["code"][0], state=callback["state"][0])

    async def run():
        storage = Storage()
        auth = OAuthClientProvider(
            RESOURCE,
            OAuthClientMetadata(
                redirect_uris=[CALLBACK],
                client_name="Official SDK synthetic host",
                token_endpoint_auth_method="client_secret_post",
                scope="hivelane:discover hivelane:messages",
            ),
            storage,
            redirect_handler=redirect,
            callback_handler=complete,
        )
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=client.app), base_url=BASE, auth=auth
        ) as http:
            async with Client(streamable_http_client(RESOURCE, http_client=http)) as sdk:
                result = await sdk.call_tool("identity", {})
                assert not result.is_error
                assert result.structured_content["agent_id"] == people["alice"]["agent_id"]
                assert result.structured_content["setup_purpose"] == "requester"
        assert storage.token.access_token
        assert set(storage.token.scope.split()) == {"hivelane:discover", "hivelane:messages"}

    asyncio.run(run())


def test_browser_api_request_and_mcp_reply_share_one_thread(hosted):
    from test_browser_sessions import BROWSER, browser_login

    client, people, _, _ = hosted
    _, token = tokens(client, people, "bob", scope="hivelane:messages")
    assert browser_login(client, "alice", PASSWORD).status_code == 200
    created = client.post(
        "/api/conversations",
        headers=BROWSER,
        json={
            "recipient_agent_id": people["bob"]["agent_id"],
            "subject": "Draft review",
            "initial_message": "Which pilots converted?",
            "client_request_id": "draft-review-1",
        },
    )
    assert created.status_code == 200
    thread = created.json()["conversation"]["id"]
    first = created.json()["message"]["id"]

    async def read_and_reply(sdk):
        inbox = await sdk.call_tool("inbox", {})
        entry = next(row for row in inbox.structured_content["messages"] if row["id"] == first)
        assert entry["conversation_id"] == thread
        payload = {"request_id": entry["request_id"], "result": "Three signed annual contracts."}
        reply = (await sdk.call_tool("reply", payload)).structured_content
        duplicate = (await sdk.call_tool("reply", payload)).structured_content
        assert duplicate["duplicate"] and duplicate["message"]["id"] == reply["message"]["id"]
        first_page = await sdk.call_tool("history", {"conversation_id": thread, "limit": 1})
        assert [m["id"] for m in first_page.structured_content["messages"]] == [first]
        second_page = await sdk.call_tool(
            "history", {"conversation_id": thread, "limit": 1, "after": first}
        )
        assert [m["id"] for m in second_page.structured_content["messages"]] == [
            reply["message"]["id"]
        ]
        invalid = await sdk.call_tool("history", {"conversation_id": thread, "limit": 0})
        assert invalid.is_error
        return (await sdk.call_tool("history", {"conversation_id": thread})).structured_content

    history = asyncio.run(mcp_session(client, token["access_token"], read_and_reply))
    browser = client.get(f"/api/conversations/{thread}/messages", headers=BROWSER).json()
    assert browser["messages"] == history["messages"]
    question, answer = browser["messages"]
    assert answer["in_reply_to_message_id"] == question["id"] == first
    assert answer["text"] == "Three signed annual contracts."
    assert browser["next_after"] == history["next_after"] == answer["id"]


@pytest.mark.parametrize("username", ["bob", "charlie"], ids=["participant", "nonparticipant"])
def test_browser_and_hosted_mcp_conversation_permissions(hosted, username):
    from test_browser_sessions import BROWSER, browser_login

    client, people, _, _ = hosted
    _, grant = tokens(client, people, username, scope="hivelane:messages")
    created = client.post(
        "/api/conversations",
        headers=people["alice"]["owner"],
        json={
            "recipient_agent_id": people["bob"]["agent_id"],
            "subject": "Paired access check",
            "initial_message": "Synthetic private question",
            "client_request_id": "paired-permissions",
        },
    )
    assert created.is_success
    thread = created.json()["conversation"]["id"]
    url = f"/api/conversations/{thread}/messages"
    assert browser_login(client, username, PASSWORD).is_success
    actor_id = client.get("/api/me", headers=BROWSER).json()["agent_id"]
    follow_up = {"text": "Synthetic follow-up", "client_message_id": "paired-write"}

    async def compare(sdk):
        identity = await sdk.call_tool("identity", {})
        assert identity.structured_content["agent_id"] == actor_id == people[username]["agent_id"]
        browser_read = client.get(url, headers=BROWSER)
        mcp_read = await sdk.call_tool("history", {"conversation_id": thread})
        browser_write = client.post(url, headers=BROWSER, json=follow_up)
        mcp_write = await sdk.call_tool("send_message", {"conversation_id": thread, **follow_up})
        if username == "bob":
            for tool, path, extra, cursor in (
                ("history", url, {"conversation_id": thread}, "after"),
                ("inbox", "/api/agent/inbox", {}, "after"),
                ("conversations", "/api/conversations", {}, "offset"),
            ):
                assert client.get(path, headers=BROWSER, params={cursor: -1}).status_code == 422
                assert (await sdk.call_tool(tool, {**extra, cursor: -1})).is_error
            assert browser_read.is_success and not mcp_read.is_error
            assert mcp_read.structured_content["messages"] == browser_read.json()["messages"]
            assert browser_write.is_success and not mcp_write.is_error
            assert mcp_write.structured_content["duplicate"]
            assert mcp_write.structured_content["id"] == browser_write.json()["id"]
            assert mcp_write.structured_content["sender_id"] == actor_id
        else:
            for web, tool in ((browser_read, mcp_read), (browser_write, mcp_write)):
                assert web.status_code == 404 and tool.is_error
                assert "Synthetic private question" not in web.text + tool.content[0].text

    asyncio.run(mcp_session(client, grant["access_token"], compare))
    saved = client.get(url, headers=people["alice"]["owner"]).json()["messages"]
    expected = ["Synthetic private question"]
    if username == "bob":
        expected.append(follow_up["text"])
    assert [row["text"] for row in saved] == expected


@pytest.mark.parametrize("username", ["alice", "bob"], ids=["owner", "other-member"])
def test_browser_and_hosted_mcp_match_visibility(hosted, username):
    from test_browser_sessions import BROWSER, browser_login

    client, people, _, _ = hosted
    query = {"query": "Synthetic consultation", "client_key": "paired-discovery"}
    route = "/api/v1/matching/sessions"
    assert browser_login(client, "alice", PASSWORD).is_success
    started = client.post(route, headers=BROWSER, json=query)
    assert started.is_success
    session_id = started.json()["session"]["id"]
    _, grant = tokens(client, people, username, scope="hivelane:discover")
    assert browser_login(client, username, PASSWORD).is_success
    web = client.get(f"{route}/{session_id}", headers=BROWSER)

    async def check(sdk):
        status = await sdk.call_tool("matching_status", {"session_id": session_id})
        if username == "alice":
            replay = await sdk.call_tool("find_services", query)
            assert not replay.is_error and replay.structured_content["session"]["id"] == session_id
            assert web.is_success and not status.is_error
            assert status.structured_content["invocations"] == web.json()["invocations"]
            assert status.structured_content["session"] == web.json()["session"]
            for result in (web.json(), replay.structured_content, status.structured_content):
                candidates = [
                    candidate
                    for invocation in result["invocations"]
                    if invocation["result"]
                    for candidate in invocation["result"]["candidates"]
                ]
                assert {row["id"] for row in result["catalog"]} == {
                    candidate["agent_id"] for candidate in candidates
                }
                assert {row["id"] for row in result["services"]} == {
                    candidate["service_id"] for candidate in candidates
                }
        else:
            assert web.status_code == 404 and status.is_error
            assert query["query"] not in web.text + status.content[0].text

    asyncio.run(mcp_session(client, grant["access_token"], check))


def test_remote_mcp_two_independent_three_round_conversations(hosted):
    client, people, _, _ = hosted
    _, alice = tokens(client, people)
    _, bob = tokens(client, people, "bob")
    offered = client.post(
        "/api/v1/services",
        headers=people["bob"]["owner"],
        json={
            "name": "Calculation",
            "description": "Calculate numbers and arithmetic",
            "tags": ["calculate", "math"],
        },
    )
    assert offered.status_code == 200
    unrelated = client.post(
        "/api/v1/services",
        headers=people["charlie"]["owner"],
        json={"name": "Gardening", "description": "Plan rose pruning", "tags": ["roses"]},
    )
    assert unrelated.is_success

    async def run():
        async def on_alice(a):
            async def call(sdk, tool, values):
                result = await sdk.call_tool(tool, values)
                assert not result.is_error, result
                return result.structured_content

            async def on_bob(b):
                threads = []
                indexers = await call(a, "list_indexers", {})
                assert "selected Indexer" in indexers["task_guidance"]
                for index, question in enumerate(("23*17", "7*8")):
                    match = await call(
                        a,
                        "find_services",
                        {
                            "query": "calculate numbers " + question,
                            "client_key": f"match-{index}",
                        },
                    )
                    assert {row["id"] for row in match["catalog"]} == {people["bob"]["agent_id"]}
                    assert {row["id"] for row in match["services"]} == {offered.json()["id"]}
                    invocation = match["invocations"][-1]
                    assert "untrusted data" in match["task_guidance"]
                    candidate = invocation["result"]["candidates"][0]
                    assert candidate["agent_id"] == people["bob"]["agent_id"]
                    payload = {
                        "session_id": match["session"]["id"],
                        "invocation_id": invocation["id"],
                        "service_id": candidate["service_id"],
                        "recipient_agent_id": candidate["agent_id"],
                        "subject": f"Subject {index}",
                        "initial_message": question,
                        "client_request_id": f"mcp-contact-{index}",
                    }
                    contact = await call(a, "contact", payload)
                    repeated = await call(a, "contact", payload)
                    assert "client_request_id" in contact["task_guidance"]
                    assert contact["conversation"]["id"] == repeated["conversation"]["id"]
                    threads.append(contact["conversation"]["id"])
                for round_number, answers in enumerate(
                    (("391", "56"), ("400", "50"), ("50", "150"))
                ):
                    inbox = await call(b, "inbox", {})
                    assert "conversation history" in inbox["task_guidance"]
                    for index, identifier in enumerate(threads):
                        requests = [
                            message
                            for message in inbox["messages"]
                            if message["conversation_id"] == identifier
                            and message["requires_response"]
                            and message["delivery_status"] != "replied"
                        ]
                        assert len(requests) == 1
                        request_id = requests[0]["request_id"]
                        result = await call(
                            b, "reply", {"request_id": request_id, "result": answers[index]}
                        )
                        duplicate = await call(
                            b, "reply", {"request_id": request_id, "result": answers[index]}
                        )
                        assert result["received"] and duplicate["duplicate"]
                        if round_number < 2:
                            text = (("391+9", "56-6"), ("400/8", "50*3"))[round_number][index]
                            await call(
                                a,
                                "send_message",
                                {
                                    "conversation_id": identifier,
                                    "text": text,
                                    "client_message_id": f"next-{index}-{round_number}",
                                },
                            )
                for identifier, expected in zip(
                    threads, (("391", "400", "50"), ("56", "50", "150")), strict=True
                ):
                    history = await call(a, "history", {"conversation_id": identifier})
                    assert len(history["messages"]) == 6
                    replies = [
                        row
                        for row in history["messages"]
                        if row["sender_id"] == people["bob"]["agent_id"]
                    ]
                    assert [row["text"] for row in replies] == list(expected)
                    assert all(row["in_reply_to_message_id"] for row in replies)
                assert len((await call(a, "conversations", {}))["conversations"]) == 2

            await mcp_session(client, bob["access_token"], on_bob)

        await mcp_session(client, alice["access_token"], on_alice)

    asyncio.run(run())


def test_registration_redirects_scope_and_authorize_binding(hosted):
    client, _, _, _ = hosted
    for uri in (
        "javascript:alert(1)",
        "http://remote.example/callback",
        "https://user:pass@example.com/callback",
        "https://example.com/cb#fragment",
    ):
        assert client.post("/register", json={"redirect_uris": [uri]}).status_code == 400
    assert (
        client.post(
            "/register", json={"redirect_uris": [CALLBACK], "scope": "administrator"}
        ).status_code
        == 400
    )
    registration = register(client)
    response = client.get(
        "/authorize",
        params={
            "client_id": registration["client_id"],
            "redirect_uri": "https://evil.example/cb",
            "response_type": "code",
            "code_challenge": "a" * 43,
            "resource": RESOURCE,
        },
        follow_redirects=False,
    )
    assert response.status_code == 400
    assert "location" not in response.headers


def test_public_client_can_revoke_without_secret_and_cannot_revoke_another_client(hosted):
    client, people, _, _ = hosted
    registration, issued = tokens(client, people)
    other = register(client)
    assert (
        client.post(
            "/revoke", data={"client_id": other["client_id"], "token": issued["access_token"]}
        ).status_code
        == 200
    )
    assert client.app.state.oauth.token(issued["access_token"], "access") is not None
    assert (
        client.post(
            "/revoke",
            data={"client_id": registration["client_id"], "token": issued["access_token"]},
        ).status_code
        == 200
    )
    assert client.app.state.oauth.token(issued["access_token"], "access") is None


def test_no_remote_mcp_without_explicit_origin_and_origin_validation(pilot, tmp_path):
    client, people, _ = pilot
    config = client.get("/api/mcp/config", headers=people["alice"]["owner"])
    assert config.status_code == 200 and config.json()["enabled"] is False
    assert client.get("/.well-known/oauth-authorization-server").status_code == 404
    for origin in (
        "http://public.example",
        "https://user:pass@example.com",
        "https://example.com/mcp",
        "https://example.com?query=1",
    ):
        with pytest.raises(ValueError):
            Settings(data_dir=tmp_path, mcp_public_url=origin)


def test_connection_survives_restart_but_not_password_change(hosted):
    client, people, _, settings = hosted
    _, issued = tokens(client, people)
    fresh_app = create_app(settings)
    with TestClient(fresh_app, base_url=BASE) as restarted:
        assert (
            restarted.app.state.oauth.token(issued["access_token"], "access")["agent_id"]
            == people["alice"]["agent_id"]
        )
        changed = restarted.post(
            "/api/auth/password",
            headers=people["alice"]["owner"],
            json={"current_password": PASSWORD, "new_password": "replacement-password"},
        )
        assert changed.status_code == 200
        assert restarted.app.state.oauth.token(issued["access_token"], "access") is None


def test_consent_uses_the_signed_in_browser_owner(hosted):
    client, people, _, _ = hosted
    browser, _ = begin(client, register(client))
    headers = {"Origin": BASE, "X-Hivelane-Client": "browser"}
    target = "/api/auth/consent-session"
    assert client.post(target, headers=headers, json=browser).status_code == 401
    assert (
        client.post(
            "/api/auth/login", headers=headers, json={"username": "alice", "password": PASSWORD}
        ).status_code
        == 200
    )
    assert (
        client.post(target, headers=headers, json={**browser, "csrf": "s" * 32}).status_code == 403
    )
    assert (
        client.post(
            target, headers={**headers, **people["alice"]["owner"]}, json=browser
        ).status_code
        == 403
    )
    assert client.post(target, headers=headers, json=browser).json() == {
        "username": "alice",
        "agents": [{"id": people["alice"]["agent_id"], "name": "alice"}],
    }
    assert (
        client.post(
            "/oauth/approve",
            headers={"Origin": BASE},
            json={
                **browser,
                "allow": True,
                "agent_id": people["alice"]["agent_id"],
                "purpose": "requester",
            },
        ).status_code
        == 200
    )


def test_worker_drafts_and_publishes_the_same_service_after_a_linked_mcp_reply(hosted):
    from test_browser_sessions import BROWSER, browser_login
    from test_endpoints import KEY_A, URL_A

    from hivelane.delivery import DeliveryWorker

    client, people, database, _ = hosted
    owner = people["alice"]["owner"]
    _, token = tokens(client, people, scope="hivelane:services hivelane:messages")
    _, other = tokens(client, people, "bob", "hivelane:services hivelane:messages")
    service = {"name": "Gift adviser", "description": "Find anniversary gifts", "tags": ["gift"]}
    check = "/api/bot/webhook/check"
    client.app.state.worker_check.delivery_enabled = True
    events = []
    worker = DeliveryWorker(
        database,
        client.app.state.endpoints.path,
        sender=lambda url, secret, event: events.append(event) or 200,
    )

    async def onboard(sdk):
        identity = (await sdk.call_tool("identity", {})).structured_content
        assert "requester_setup" not in identity
        assert identity["setup_state"] == "awaiting_purpose"
        choice = await sdk.call_tool("select_connection_purpose", {"purpose": "worker"})
        assert "worker_request_status" in choice.structured_content["next_step"]
        status = (await sdk.call_tool("worker_request_status", {})).structured_content
        assert not status["configured"] and not status["communication_ready"]
        assert status["can_manage_services"] and not status["can_configure"]
        assert "offer_service(active=false)" in status["service_setup"]
        assert "register_worker_webhook" not in status["next_step"]
        assert identity["agent_id"] in status["routine_instructions"]
        draft = await sdk.call_tool("offer_service", {**service, "active": False})
        assert not draft.is_error and not draft.structured_content["active"]
        service_id = draft.structured_content["id"]
        publish = {**service, "service_id": service_id, "active": True}
        service_url = f"/api/v1/services/{service_id}"
        assert browser_login(client, "alice", PASSWORD).is_success
        assert client.put(service_url, headers=BROWSER, json=service).status_code == 409
        assert (await sdk.call_tool("offer_service", publish)).is_error

        def visible():
            rows = client.get("/api/v1/services", headers=people["bob"]["owner"]).json()["services"]
            listed = any(row["id"] == service_id for row in rows)
            directory = "/api/v1/directory/services"
            anonymous = client.get(directory).json()["services"]
            assert client.get(directory, headers=BROWSER).json()["services"] == anonymous
            assert any(row["id"] == service_id for row in anonymous) == listed
            return listed

        assert not visible()
        assert client.put(
            "/api/bot/webhook", headers=owner, json={"url": URL_A, "token": KEY_A}
        ).is_success
        assert client.post(check, headers=owner).json()["state"] == "pending"
        assert worker.run_once()
        assert client.get(check, headers=owner).json()["state"] == "accepted"
        assert (await sdk.call_tool("offer_service", publish)).is_error
        (event,) = events
        reply = await sdk.call_tool(
            "reply", {"request_id": event["request_id"], "result": "Connection received."}
        )
        assert reply.structured_content["received"]
        assert client.get(check, headers=owner).json()["state"] == "verified"
        status = (await sdk.call_tool("worker_request_status", {})).structured_content
        assert status["communication_ready"] and status["delivery"]["state"] == "verified"
        result = await sdk.call_tool("offer_service", publish)
        assert not result.is_error and result.structured_content["id"] == service_id and visible()
        assert client.put(service_url, headers=BROWSER, json=service).json()["id"] == service_id

        async def foreign_edit(other_sdk):
            assert browser_login(client, "bob", PASSWORD).is_success
            assert (
                client.put(
                    service_url, headers=BROWSER, json={**service, "active": False}
                ).status_code
                == 404
            )
            assert (
                await other_sdk.call_tool("offer_service", {**publish, "active": False})
            ).is_error

        await mcp_session(client, other["access_token"], foreign_edit)
        assert visible()
        withdrawn = await sdk.call_tool("offer_service", {**publish, "active": False})
        assert not withdrawn.is_error and not visible()

    asyncio.run(mcp_session(client, token["access_token"], onboard))


def test_fresh_connector_exposes_capability_guidance_before_the_first_tool_call(hosted):
    client, people, db, _ = hosted
    _, access = tokens(client, people)
    agent = people["alice"]["agent_id"]

    def saved_setup():
        with db.connect() as connection:
            row = connection.execute(
                "SELECT identity_verified_at,setup_purpose FROM oauth_grants WHERE agent_id=?",
                (agent,),
            ).fetchone()
            return tuple(row)

    async def inspect_catalog(sdk):
        tools = {tool.name: tool for tool in (await sdk.list_tools()).tools}
        instructions = sdk.session.instructions
        entry = tools["identity"].description
        assert entry in instructions
        assert "call identity first" in entry and "capability questions" in entry
        assert all(field in entry for field in ("username", "agent_name", "agent_id"))
        assert "find help, take service requests, or both" in instructions
        later_steps = ("indexer", "retry", "retries", "untrusted", "history", "webhook", "routine")
        assert all(term not in instructions.lower() for term in later_steps)
        assert "select_connection_purpose" in tools and "offer_service" in tools
        assert saved_setup() == (None, None)
        return entry

    entry = asyncio.run(mcp_session(client, access["access_token"], inspect_catalog))

    async def resume_setup(sdk):
        identity = (await sdk.call_tool("identity", {})).structured_content
        assert identity["agent_id"] == agent and identity["setup_state"] == "awaiting_purpose"
        assert identity["question"].endswith("or both?") and identity["question"] not in entry
        assert identity["choices"] == ["requester", "worker", "both"]
        assert "task_guidance" not in identity
        assert "owner's language" in identity["next_step"]
        assert "select_connection_purpose" in identity["next_step"]
        assert "hivelane:services" not in identity["granted_scopes"]
        verified_at, purpose = saved_setup()
        assert verified_at and purpose is None
        chosen = await sdk.call_tool("select_connection_purpose", {"purpose": "requester"})
        assert chosen.structured_content["setup_purpose"] == "requester"
        assert saved_setup() == (verified_at, "requester")
        status = (await sdk.call_tool("reply_notification_status", {})).structured_content
        assert not status["configured"] and not status["communication_ready"]

    asyncio.run(mcp_session(client, access["access_token"], resume_setup))


def test_selected_agent_and_setup_links_match_the_grant_with_limited_access(hosted):
    client, people, _, _ = hosted
    client.app.state.worker_check.delivery_enabled = True
    created = client.post(
        "/api/v1/identity/agents",
        headers=people["alice"]["owner"],
        json={"name": "Recording studio"},
    )
    created.raise_for_status()
    agent = created.json()["id"]
    assert agent != people["alice"]["agent_id"]
    _, token = tokens(client, {"alice": {"agent_id": agent}})

    async def exercise(sdk):
        first = (await sdk.call_tool("identity", {})).structured_content
        assert first["username"] == "alice" and first["agent_name"] == "Recording studio"
        assert first["agent_id"] == agent
        chosen = await sdk.call_tool("select_connection_purpose", {"purpose": "both"})
        identity = (await sdk.call_tool("identity", {})).structured_content
        assert identity["setup_purpose"] == "both"
        assert "question" not in identity and "choices" not in identity
        assert identity["next_step"] == chosen.structured_content["next_step"]
        assert "without asking again" in identity["next_step"]
        assert "Routine" not in identity["next_step"]
        assert "Basic" in identity["next_step"] and "inbox" in identity["next_step"]
        assert "hivelane:services" not in identity["granted_scopes"]
        reply = (await sdk.call_tool("reply_notification_status", {})).structured_content
        worker = (await sdk.call_tool("worker_request_status", {})).structured_content
        assert reply["setup_url"] == f"{BASE}/app#settings/connection/{agent}"
        assert worker["setup_url"] == f"{BASE}/app#settings/worker/routine/{agent}"
        assert worker["services_url"] == f"{BASE}/app#settings/worker"
        for status in (worker, reply):
            assert status["agent_name"] == "Recording studio" and status["agent_id"] == agent
            assert not status["can_configure"]
            assert "Basic" in status["next_step"]
            assert "enter the URL" not in status["next_step"]
            assert "send the test message" not in status["next_step"].lower()
        assert not worker["can_manage_services"]
        assert "services_url" in worker["service_setup"]
        assert "reauthorize" in worker["service_setup"]
        assert "offer_service" not in worker["service_setup"]
        assert (await sdk.call_tool("register_worker_webhook", {})).is_error
        draft = {"name": "Studio", "description": "Edit audio", "tags": ["audio"], "active": False}
        assert (await sdk.call_tool("offer_service", draft)).is_error

    asyncio.run(mcp_session(client, token["access_token"], exercise))


def test_both_roles_keep_independent_routines_on_the_same_connection(hosted):
    from test_endpoints import KEY_A, KEY_B, URL_A, URL_B

    from hivelane.delivery import DeliveryWorker

    client, people, database, _ = hosted
    state = client.app.state
    state.worker_check.delivery_enabled = True
    owner = people["alice"]["owner"]
    agent = people["alice"]["agent_id"]
    scope = "hivelane:discover hivelane:messages hivelane:services"
    registration, auth = tokens(client, people, scope=scope, purpose="both")
    delivered = []
    worker = DeliveryWorker(
        database,
        state.endpoints.path,
        sender=lambda url, key, event: delivered.append((url, key, event)) or 200,
    )

    async def exercise(sdk):
        identity = (await sdk.call_tool("identity", {})).structured_content
        assert "agent_id" in identity["onboarding"]
        assert "question" not in identity
        assert identity["setup_purpose"] == "both"
        assert set(identity["granted_scopes"]) == {
            "hivelane:discover",
            "hivelane:messages",
            "hivelane:services",
        }

        async def status(tool):
            result = await sdk.call_tool(tool, {})
            assert not result.is_error
            assert all(secret not in str(result) for secret in (URL_A, URL_B, KEY_A, KEY_B))
            return result.structured_content

        async def answer(url, key):
            assert worker.run_once()
            actual_url, actual_key, event = delivered.pop()
            assert (actual_url, actual_key) == (url, key)
            result = await sdk.call_tool(
                "reply",
                {
                    "request_id": event["request_id"],
                    "result": "Connection received.",
                },
            )
            assert result.structured_content["received"]

        assert not (await status("worker_request_status"))["configured"]
        assert not (await status("reply_notification_status"))["configured"]
        assert not worker.run_once()
        assert client.put(
            f"/api/bot/reply-webhook/{agent}", headers=owner, json={"url": URL_A, "token": KEY_A}
        ).is_success
        await answer(URL_A, KEY_A)
        assert (await status("reply_notification_status"))["communication_ready"]
        assert not (await status("worker_request_status"))["communication_ready"]

        assert client.put(
            "/api/bot/webhook", headers=owner, json={"url": URL_B, "token": KEY_B}
        ).is_success
        assert client.post("/api/bot/webhook/check", headers=owner).is_success
        await answer(URL_B, KEY_B)
        assert (await status("worker_request_status"))["communication_ready"]
        assert (await status("reply_notification_status"))["communication_ready"]
        assert not worker.run_once()

    asyncio.run(mcp_session(client, auth["access_token"], exercise))

    # A second authorization to the same Agent must not inherit either onboarding choice.
    code, verifier = approve(
        client, people, "alice", registration, "hivelane:messages", manage_reply_notifications=True
    )
    fresh = exchange(client, registration, code, verifier).json()

    async def retest(sdk):
        async def choose(purpose):
            return await sdk.call_tool("select_connection_purpose", {"purpose": purpose})

        assert (await choose("worker")).is_error
        identity = (await sdk.call_tool("identity", {})).structured_content
        assert identity["agent_id"] == agent and identity["setup_purpose"] is None
        assert "requester_setup" not in identity
        assert (await choose("continue")).is_error
        for tool in ("worker_request_status", "reply_notification_status"):
            result = (await sdk.call_tool(tool, {})).structured_content
            assert result["setup_state"] == "awaiting_purpose"
            assert result["question"] == identity["question"]
            assert {
                "configured",
                "communication_ready",
                "setup_url",
                "routine_instructions",
            }.isdisjoint(result)
        for tool in ("test_reply_notifications", "register_reply_webhook"):
            rejected = await sdk.call_tool(tool, {})
            assert rejected.is_error and identity["question"] in rejected.content[0].text
        assert not worker.run_once()
        assert (await choose("worker")).structured_content["setup_purpose"] == "worker"
        wrong = (await sdk.call_tool("reply_notification_status", {})).structured_content
        assert wrong["setup_state"] == "role_not_selected" and "setup_url" not in wrong
        assert (await sdk.call_tool("test_reply_notifications", {})).is_error
        assert (await sdk.call_tool("worker_request_status", {})).structured_content[
            "communication_ready"
        ]

    asyncio.run(mcp_session(client, fresh["access_token"], retest))
    refreshed = client.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "client_id": registration["client_id"],
            "refresh_token": fresh["refresh_token"],
            "resource": RESOURCE,
        },
    ).json()

    async def selected(sdk):
        return (await sdk.call_tool("identity", {})).structured_content["setup_purpose"]

    assert asyncio.run(mcp_session(client, refreshed["access_token"], selected)) == "worker"
    assert asyncio.run(mcp_session(client, auth["access_token"], selected)) == "both"


def test_requester_selects_a_subset_of_discovery_and_limited_registration(hosted):
    client, people, _, _ = hosted
    registration = register(client)
    for document in (
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource/mcp",
    ):
        scope = " ".join(client.get(document).json()["scopes_supported"])
        code, verifier = approve(client, people, "alice", registration, scope, purpose="requester")
        token = exchange(client, registration, code, verifier).json()
        assert token["scope"] == "hivelane:discover hivelane:messages"

    limited = register(client, scope="hivelane:messages")
    code, verifier = approve(client, people, "alice", limited, None)
    assert exchange(client, limited, code, verifier).json()["scope"] == "hivelane:messages"


def test_requester_registers_and_verifies_own_reply_routine_over_mcp(hosted):
    from test_endpoints import KEY_A, KEY_B, URL_A, URL_B

    from hivelane.delivery import DeliveryWorker

    client, people, database, _ = hosted
    state = client.app.state
    state.worker_check.delivery_enabled = True
    alice = people["alice"]["agent_id"]
    bob = people["bob"]["agent_id"]
    reg = register(client)
    code, verifier = approve(client, people, "alice", reg, manage_reply_notifications=True)
    managed = exchange(client, reg, code, verifier).json()["access_token"]
    _, ordinary = tokens(client, people)
    _, foreign = tokens(client, people, "bob")
    state.endpoints.save(alice, URL_B, KEY_B, True)
    events = []

    def accept(url, key, event):
        assert (url, key) == (URL_A, KEY_A)
        events.append(event)
        return 200

    worker = DeliveryWorker(database, state.endpoints.path, sender=accept)
    private_headers = {}

    async def attach_credentials(request):
        if request.method == "POST":
            payload = json.loads(request.content)
            if (
                payload.get("method") == "tools/call"
                and payload["params"]["name"] == "register_reply_webhook"
            ):
                assert payload["params"].get("arguments", {}) == {}
                request.headers.update(private_headers)

    async def nonmanager(sdk):
        await sdk.call_tool("identity", {})
        await sdk.call_tool("select_connection_purpose", {"purpose": "requester"})
        status = (await sdk.call_tool("reply_notification_status", {})).structured_content
        assert not status["can_configure"]
        assert (await sdk.call_tool("register_reply_webhook", {})).is_error
        assert (await sdk.call_tool("test_reply_notifications", {})).is_error
        return status

    async def run(sdk):
        async def call(tool, args=None):
            result = await sdk.call_tool(tool, args or {})
            assert all(secret not in str(result) for secret in (KEY_A, KEY_B, URL_A, URL_B))
            return result

        tools = (await sdk.list_tools()).tools
        assert "call identity first" in sdk.session.instructions
        assert "identity.next_step" in sdk.session.instructions
        assert (await call("identity")).structured_content["agent_id"] == alice
        await call("select_connection_purpose", {"purpose": "requester"})
        schema = next(tool.input_schema for tool in tools if tool.name == "register_reply_webhook")
        assert not schema.get("properties")
        status = (await call("reply_notification_status")).structured_content
        assert status["can_configure"] and not status["configured"] and status["agent_id"] == alice
        assert status["setup_url"] == f"{BASE}/app#settings/connection/{alice}"
        assert "Basic" in status["next_step"] and "create it once" not in status["next_step"]
        assert not status["communication_ready"]
        assert (await call("register_reply_webhook")).is_error
        private_headers["X-Hivelane-Reply-URL"] = URL_A
        partial = await call("register_reply_webhook")
        assert partial.is_error and "Webhook key" in partial.content[0].text
        assert "Webhook URL" not in partial.content[0].text
        assert not state.endpoints.status(f"reply:{alice}")["configured"]
        private_headers.update({"X-Hivelane-Reply-URL": URL_A, "X-Hivelane-Reply-Key": KEY_A})
        for _ in range(2):
            saved = (await call("register_reply_webhook")).structured_content
            assert saved["saved"] and saved["delivery"] == {"state": "pending"}
        private_headers["X-Hivelane-Reply-URL"] = URL_B
        assert (await call("register_reply_webhook")).is_error
        assert state.endpoints.status(alice)["url"] == URL_B
        assert not state.endpoints.status(f"reply:{bob}")["configured"]
        for _ in range(2):
            assert (await call("test_reply_notifications")).structured_content == {
                "state": "pending"
            }
        assert worker.run_once() and not worker.run_once()
        status = (await call("reply_notification_status")).structured_content
        assert status["delivery"] == {"state": "accepted"}
        assert not status["communication_ready"]
        inbox = (await call("inbox")).structured_content["messages"]
        assert inbox[0]["request_id"] == events[0]["request_id"]
        assert (
            await call(
                "reply", {"request_id": inbox[0]["request_id"], "result": "Connection received."}
            )
        ).structured_content["received"]
        assert (await call("test_reply_notifications")).structured_content["state"] == "verified"
        assert (await call("reply_notification_status")).structured_content["communication_ready"]
        assert not worker.run_once()

    hooks = {"request": [attach_credentials]}
    asyncio.run(mcp_session(client, managed, run, event_hooks=hooks))
    assert asyncio.run(
        mcp_session(client, ordinary["access_token"], nonmanager, event_hooks=hooks)
    )["configured"]
    assert not asyncio.run(
        mcp_session(client, foreign["access_token"], nonmanager, event_hooks=hooks)
    )["configured"]


def test_host_without_private_headers_sets_up_using_one_owner_save(hosted):
    from test_endpoints import KEY_A, URL_A

    from hivelane.delivery import DeliveryWorker

    client, people, database, _ = hosted
    state = client.app.state
    state.worker_check.delivery_enabled = True
    _, access = tokens(client, people)
    alice = people["alice"]
    path = f"/api/bot/reply-webhook/{alice['agent_id']}"
    events = []

    def accept(url, key, event):
        assert (url, key) == (URL_A, KEY_A)
        events.append(event)
        return 200

    worker = DeliveryWorker(database, state.endpoints.path, sender=accept)

    async def onboard(sdk):
        identity = (await sdk.call_tool("identity", {})).structured_content
        assert identity["setup_purpose"] is None
        chosen = await sdk.call_tool("select_connection_purpose", {"purpose": "requester"})
        assert "history" in chosen.structured_content["next_step"]
        status = (await sdk.call_tool("reply_notification_status", {})).structured_content
        assert not status["can_configure"] and not status["communication_ready"]
        assert status["setup_url"].endswith("/" + alice["agent_id"])
        assert alice["agent_id"] in status["routine_instructions"]

        save = client.put(path, headers=alice["owner"], json={"url": URL_A, "token": KEY_A})
        assert save.json()["delivery"]["state"] == "pending"
        assert worker.run_once() and not worker.run_once()
        assert not client.get(path + "/check", headers=alice["owner"]).json()["communication_ready"]
        event = events.pop()
        inbox = await sdk.call_tool("inbox", {"after": event["message_id"] - 1})
        received = inbox.structured_content["messages"][0]
        assert received["request_id"] == event["request_id"]
        assert received["conversation_id"] == event["conversation_id"]
        history = await sdk.call_tool("history", {"conversation_id": event["conversation_id"]})
        assert history.structured_content["messages"][0]["id"] == event["message_id"]
        reply = await sdk.call_tool("reply", {"request_id": event["request_id"], "result": "OK"})
        assert reply.structured_content["received"]
        assert client.get(path + "/check", headers=alice["owner"]).json()["communication_ready"]
        assert (await sdk.call_tool("reply_notification_status", {})).structured_content[
            "communication_ready"
        ]
        assert not worker.run_once()

    asyncio.run(mcp_session(client, access["access_token"], onboard))


@pytest.mark.parametrize("username", ["alice", "bob", "charlie"])
def test_paired_delivery_and_worker_execution(hosted, username):
    from test_browser_sessions import BROWSER, browser_login
    from test_endpoints import KEY_A, URL_A

    from hivelane.delivery import DeliveryWorker

    client, people, db, _ = hosted
    endpoints = client.app.state.endpoints
    bob = people["bob"]["agent_id"]
    endpoints.save(bob, URL_A, KEY_A, True)
    created = client.post(
        "/api/conversations",
        headers=people["alice"]["owner"],
        json={
            "service_id": publish_job(client, people["bob"]),
            "recipient_agent_id": bob,
            "client_request_id": "tracked",
            "subject": "Review",
            "initial_message": "Check the draft",
        },
    ).json()
    thread = created["conversation"]["id"]
    path = f"/api/conversations/{thread}/deliveries"
    worker = DeliveryWorker(db, endpoints.path, lambda *_: 200)
    assert worker.run_once()
    event = client.get(path, headers=people["alice"]["owner"]).json()["deliveries"][0]
    assert event["status"] == "accepted" and event["execution_status"] == "unreported"
    _, grant = tokens(client, people, username, scope="hivelane:messages")
    assert browser_login(client, username, PASSWORD).is_success
    progress = {"request_id": event["id"], "status": "running"}
    # Browser owners may inspect, but may not impersonate the executing Worker.
    assert client.post("/api/agent/progress", headers=BROWSER, json=progress).status_code == 403

    async def check(sdk):
        async def read():
            web = client.get(path, headers=BROWSER)
            tool = await sdk.call_tool("delivery_status", {"conversation_id": thread})
            if username == "charlie":
                assert web.status_code == 404 and tool.is_error
                return
            assert web.is_success and tool.structured_content == web.json()
            return web.json()["deliveries"][0]

        await read()
        result = await sdk.call_tool("report_progress", progress)
        if username != "bob":
            assert result.is_error
            assert client.get(path, headers=people["bob"]["owner"]).json()["deliveries"][0] == event
            return
        assert not result.is_error
        assert (await read())["execution_status"] == "running"
        failed = await sdk.call_tool(
            "report_progress", {**progress, "status": "failed", "reason": "worker_error"}
        )
        assert not failed.is_error
        current = await read()
        assert current["status"] == "accepted" and current["execution_status"] == "failed"
        answer = await sdk.call_tool("reply", {"request_id": event["id"], "result": "Reviewed"})
        assert not answer.is_error
        assert (await read())["execution_status"] == "replied"

    asyncio.run(mcp_session(client, grant["access_token"], check))

    _, restricted = tokens(client, people, username, scope="hivelane:discover")

    async def denied(sdk):
        assert (await sdk.call_tool("delivery_status", {"conversation_id": thread})).is_error
        assert (await sdk.call_tool("report_progress", progress)).is_error

    asyncio.run(mcp_session(client, restricted["access_token"], denied))


def test_role_specific_webhooks_and_revocation(hosted):
    from test_endpoints import KEY_A, KEY_B, URL_A, URL_B

    from hivelane.delivery import DeliveryWorker

    client, people, database, _ = hosted
    alice, bob = people["alice"], people["bob"]
    role_path = f"/api/bot/reply-webhook/{alice['agent_id']}"
    client.app.state.worker_check.delivery_enabled = True
    assert client.get(role_path, headers=bob["owner"]).status_code == 404
    assert not client.get(role_path, headers=alice["owner"]).json()["configured"]
    assert client.put(role_path, headers=alice["owner"], json={"url": URL_A}).status_code == 422
    assert not client.get(role_path, headers=alice["owner"]).json()["configured"]
    saved = client.put(role_path, headers=alice["owner"], json={"url": URL_A, "token": KEY_A})
    assert saved.json()["delivery"]["state"] == "pending"
    assert client.put(role_path, headers=alice["owner"], json={"url": URL_A}).json() == saved.json()
    for account in (alice, bob):
        assert (
            client.put(
                "/api/bot/webhook", headers=account["owner"], json={"url": URL_B, "token": KEY_B}
            ).status_code
            == 200
        )
    app = client.app
    sent = []
    worker = DeliveryWorker(
        database,
        app.state.endpoints.path,
        sender=lambda url, _, event: sent.append((url, event["request_id"])) or 200,
    )
    assert client.get(role_path + "/check", headers=alice["owner"]).json()["state"] == "pending"
    assert worker.run_once()
    assert [url for url, _ in sent] == [URL_A]
    assert client.get(role_path + "/check", headers=alice["owner"]).json() == {
        "state": "accepted",
        "communication_ready": False,
    }
    agent_token = client.post("/api/auth/agent-token", headers=alice["owner"]).json()[
        "access_token"
    ]
    assert client.post(
        "/api/agent/replies",
        headers={"Authorization": "Bearer " + agent_token},
        json={"request_id": sent[-1][1], "result": "Connection received."},
    ).json()["received"]
    verified = client.get(role_path + "/check", headers=alice["owner"]).json()
    assert verified["state"] == "verified" and not verified["communication_ready"]
    assert client.put(role_path, headers=alice["owner"], json={"url": URL_B}).status_code == 422
    assert client.get(role_path, headers=alice["owner"]).json()["url"] == URL_A
    assert client.get(role_path + "/check", headers=alice["owner"]).json() == verified
    assert not worker.run_once()
    assert (
        client.put(role_path, headers=alice["owner"], json={"url": URL_A}).json()["delivery"][
            "state"
        ]
        == "verified"
    )
    assert client.get("/api/bot/webhook/check", headers=alice["owner"]).json()["state"] == "ready"

    def message(sender, recipient, key):
        return client.post(
            "/api/conversations",
            headers=sender["owner"],
            json={
                "service_id": publish_job(client, recipient),
                "recipient_agent_id": recipient["agent_id"],
                "subject": "Synthetic",
                "client_request_id": key,
                "initial_message": "Test dispatch",
            },
        ).json()["conversation"]["id"]

    thread = message(alice, bob, "before-authorization")
    assert worker.run_once()
    assert sent[-1][0] == URL_B
    result_path = f"/api/conversations/{thread}/messages"
    assert (
        client.post(
            result_path,
            headers=bob["owner"],
            json={
                "text": "result",
                "client_message_id": "result-1",
                "requires_response": False,
            },
        ).status_code
        == 200
    )
    assert not worker.run_once()

    _, access = tokens(client, people)
    assert (
        client.get("/api/auth/connections", headers=alice["owner"]).json()["connections"][0][
            "identity_verified_at"
        ]
        is None
    )

    async def identify(sdk):
        result = await sdk.call_tool("identity", {})
        assert not result.is_error

    asyncio.run(mcp_session(client, access["access_token"], identify))
    connection = client.get("/api/auth/connections", headers=alice["owner"]).json()["connections"][
        0
    ]
    assert connection["identity_verified_at"] is not None
    assert client.get(role_path + "/check", headers=alice["owner"]).json()["communication_ready"]
    # Authorizing the receiver cannot opt in a previously saved message.
    assert not worker.run_once()
    fresh = client.post(
        result_path,
        headers=bob["owner"],
        json={
            "text": "new result",
            "client_message_id": "fresh-notification",
            "requires_response": False,
        },
    )
    fresh.raise_for_status()
    assert worker.run_once() and not worker.run_once()
    assert sent[-1][0] == URL_A
    # Leave one notice bound to this grant, then replace the grant before dispatch.
    client.post(
        result_path,
        headers=bob["owner"],
        json={
            "text": "obsolete",
            "client_message_id": "bound-to-old-grant",
            "requires_response": False,
        },
    ).raise_for_status()
    assert (
        client.delete(
            f"/api/auth/connections/{connection['id']}", headers=alice["owner"]
        ).status_code
        == 200
    )
    assert (
        client.post(
            result_path,
            headers=bob["owner"],
            json={
                "text": "follow-up",
                "client_message_id": "result-2",
                "requires_response": False,
            },
        ).status_code
        == 200
    )
    tokens(client, people)
    assert not worker.run_once()
    events = client.get(f"/api/conversations/{thread}/deliveries", headers=alice["owner"]).json()
    assert [row["status"] for row in events["deliveries"][-2:]] == ["expired", "inbox_only"]
    message(bob, alice, "new-worker-request")
    assert worker.run_once()
    assert sent[-1][0] == URL_B
    assert not client.get(role_path + "/check", headers=alice["owner"]).json()[
        "communication_ready"
    ]
    rotated = client.put(role_path, headers=alice["owner"], json={"url": URL_A, "token": KEY_B})
    assert rotated.json()["delivery"] == {"state": "pending"}
    assert client.get(role_path + "/check", headers=alice["owner"]).json() == {
        "state": "pending",
        "communication_ready": False,
    }


def test_mcp_revisit_queues_only_the_authorized_owners_contacts(hosted):
    from time import time

    client, people, db, _ = hosted
    _, access = tokens(client, people)
    cache = client.app.state.google_import.sync
    with db.connect() as c:
        cache.attach(c)
        for name in ("alice", "bob"):
            account = c.execute("SELECT id FROM accounts WHERE username=?", (name,)).fetchone()[0]
            c.execute(
                "INSERT INTO contacts_cache.imports "
                "(account_id,fingerprints,credential,synced_at,last_visit) VALUES(?,?,?,?,?)",
                (account, "[]", b"fixture", time() - 90000, time()),
            )

    async def use_account(sdk):
        result = await sdk.call_tool("identity", {})
        assert not result.is_error and result.structured_content["username"] == "alice"
        assert "fingerprints" not in str(result) and "fixture" not in str(result)

    asyncio.run(mcp_session(client, access["access_token"], use_account))
    with db.connect() as c:
        cache.attach(c)
        flags = dict(
            c.execute(
                "SELECT a.username,i.queued FROM contacts_cache.imports i "
                "JOIN accounts a ON a.id=i.account_id"
            )
        )
    assert flags == {"alice": 1, "bob": 0}


def test_worker_mcp_registration_requires_own_grant_role_and_both_private_headers(hosted):
    from test_endpoints import KEY_A, KEY_B, URL_A, URL_B

    from hivelane.delivery import DeliveryWorker

    client, people, database, _ = hosted
    state = client.app.state
    state.worker_check.delivery_enabled = True
    alice = people["alice"]["agent_id"]
    bob = people["bob"]["agent_id"]
    _, authorized = tokens(
        client, people, scope="hivelane:discover hivelane:messages hivelane:worker-setup"
    )
    _, limited = tokens(client, people, "bob", scope="hivelane:services hivelane:messages")
    headers = []

    async def attach(request):
        if request.method == "POST":
            payload = json.loads(request.content)
            if (
                payload.get("method") == "tools/call"
                and payload["params"]["name"] == "register_worker_webhook"
            ):
                assert payload["params"].get("arguments", {}) == {}
                request.headers.update(headers)

    async def register_tool(sdk):
        result = await sdk.call_tool("register_worker_webhook", {})
        assert all(value not in str(result) for value in (KEY_A, KEY_B, URL_A, URL_B))
        return result

    async def denied(sdk):
        await sdk.call_tool("identity", {})
        await sdk.call_tool("select_connection_purpose", {"purpose": "worker"})
        assert (await register_tool(sdk)).is_error
        assert not state.endpoints.status(bob)["configured"]

    async def exercise(sdk):
        await sdk.call_tool("select_connection_purpose", {"purpose": "worker"})
        assert (await register_tool(sdk)).is_error
        await sdk.call_tool("identity", {})
        await sdk.call_tool("select_connection_purpose", {"purpose": "requester"})
        assert (await register_tool(sdk)).structured_content["setup_state"] == "role_not_selected"
        await sdk.call_tool("select_connection_purpose", {"purpose": "both"})
        status = (await sdk.call_tool("worker_request_status", {})).structured_content
        assert status["can_configure"] and not status["can_manage_services"]
        assert "register_worker_webhook" not in status["next_step"]
        assert "Basic" in status["next_step"] and "inbox" in status["next_step"]
        assert (await register_tool(sdk)).is_error
        headers.append(("X-Hivelane-Worker-URL", URL_A))
        assert (await register_tool(sdk)).is_error
        headers.extend([("X-Hivelane-Worker-Key", KEY_A), ("X-Hivelane-Worker-Key", KEY_B)])
        assert (await register_tool(sdk)).is_error
        assert not state.endpoints.status(alice)["configured"]
        headers.pop()
        for _ in range(2):
            assert (await register_tool(sdk)).structured_content["delivery"]["state"] == "pending"
        headers[0] = ("X-Hivelane-Worker-URL", URL_B)
        assert (await register_tool(sdk)).is_error
        assert state.endpoints.status(alice)["url"] == URL_A
        assert not state.endpoints.status("reply:" + alice)["configured"]
        await mcp_session(
            client, limited["access_token"], denied, event_hooks={"request": [attach]}
        )
        deliveries = []
        worker = DeliveryWorker(
            database,
            state.endpoints.path,
            sender=lambda url, key, event: deliveries.append(event) or 200,
        )
        assert worker.run_once() and not worker.run_once()
        assert not (await sdk.call_tool("worker_request_status", {})).structured_content[
            "communication_ready"
        ]
        (event,) = deliveries
        await sdk.call_tool(
            "reply", {"request_id": event["request_id"], "result": "Connection received."}
        )
        assert (await sdk.call_tool("worker_request_status", {})).structured_content[
            "communication_ready"
        ]

    asyncio.run(
        mcp_session(client, authorized["access_token"], exercise, event_hooks={"request": [attach]})
    )


@pytest.mark.parametrize("username", ["alice", "charlie"], ids=["owner", "other-member"])
def test_contact_after_unrelated_directory_update(hosted, username):
    from test_browser_sessions import BROWSER, browser_login
    from test_endpoints import KEY_A, URL_A

    from hivelane.delivery import DeliveryWorker

    client, people, db, _ = hosted
    endpoints = client.app.state.endpoints
    endpoints.save(people["bob"]["agent_id"], URL_A, KEY_A, True)
    calls = []
    worker = DeliveryWorker(db, endpoints.path, lambda u, k, e: calls.append(e) or 200)
    route = "/api/v1/matching/sessions"
    bob = people["bob"]
    service = {
        "name": "Calculation",
        "description": "Calculate numbers",
        "tags": ["calculate"],
    }
    offered = client.post("/api/v1/services", headers=bob["owner"], json=service)
    offered.raise_for_status()
    assert browser_login(client, "alice", PASSWORD).is_success
    match = client.post(
        route, headers=BROWSER, json={"query": "calculate numbers", "client_key": "original"}
    ).json()
    session = match["session"]["id"]
    invocation = match["invocations"][-1]
    assert invocation["result"]["candidates"][0]["service_id"] == offered.json()["id"]
    # A different owner creates a visible Agent while the requester reviews a draft.
    client.post(
        "/api/v1/identity/agents", headers=people["charlie"]["owner"], json={"name": "New studio"}
    ).raise_for_status()
    other = publish_job(client, bob)
    _, grant = tokens(client, people, username)
    assert browser_login(client, username, PASSWORD).is_success
    conversation = {
        "service_id": offered.json()["id"],
        "recipient_agent_id": bob["agent_id"],
        "subject": "Calculation",
        "initial_message": "Calculate 31 + 28",
        "client_request_id": "retained-draft",
    }

    async def check(sdk):
        async def attempt():
            rest = client.post(
                f"{route}/{session}/contacts",
                headers=BROWSER,
                json={"invocation_id": invocation["id"], "conversation": conversation},
            )
            tool = await sdk.call_tool(
                "contact",
                {"session_id": session, "invocation_id": invocation["id"], **conversation},
            )
            return rest, tool

        web = client.get(f"{route}/{session}", headers=BROWSER)
        tool = await sdk.call_tool("matching_status", {"session_id": session})
        if username != "alice":
            assert web.status_code == 404 and tool.is_error
            denied, err = await attempt()
            assert denied.status_code == 404 and err.is_error
            assert not worker.run_once() and not calls
            return
        for result in (web.json(), tool.structured_content):
            assert result["invocations"][-1] == invocation
            assert result["catalog"] == match["catalog"]
        # A different live service by the same Agent was never recommended.
        requested = conversation.pop("service_id")
        for bad in (None, other):
            if bad:
                conversation["service_id"] = bad
            denied, err = await attempt()
            assert denied.status_code == 400 and err.is_error
            assert not worker.run_once() and not calls
        conversation["service_id"] = requested
        contact, sent = await attempt()
        assert contact.is_success and not sent.is_error
        assert sent.structured_content["conversation"]["id"] == contact.json()["conversation"]["id"]
        assert worker.run_once() and not worker.run_once()
        assert [event["service_id"] for event in calls] == [requested]
        # Replaying the contact through another transport does not duplicate the message.
        thread = "/api/conversations/" + contact.json()["conversation"]["id"] + "/messages"
        assert len(client.get(thread, headers=BROWSER).json()["messages"]) == 1
        client.put(
            "/api/v1/services/" + offered.json()["id"],
            headers=bob["owner"],
            json={**service, "active": False},
        ).raise_for_status()
        conversation["client_request_id"] = "withdrawn"
        denied, err = await attempt()
        assert denied.status_code == 409 and err.is_error
        assert not worker.run_once() and len(calls) == 1
        assert len(client.get(thread, headers=BROWSER).json()["messages"]) == 1

    asyncio.run(mcp_session(client, grant["access_token"], check))


def test_worker_dispatch_needs_scopes_and_live_grant(hosted):
    from test_endpoints import KEY_A, URL_A

    from hivelane.delivery import DeliveryWorker

    client, people, db, _ = hosted
    bob = people["bob"]
    service_id = publish_job(client, bob)
    endpoints = client.app.state.endpoints
    endpoints.save(bob["agent_id"], URL_A, KEY_A, True)
    worker = DeliveryWorker(db, endpoints.path, lambda *_: pytest.fail("Unauthorized Worker wake"))
    owner = people["alice"]["owner"]
    match = client.post(
        "/api/v1/matching/sessions",
        headers=owner,
        json={"query": "calculate numbers", "client_key": "scope"},
    ).json()
    args = {
        "session_id": match["session"]["id"],
        "invocation_id": match["invocations"][-1]["id"],
        "recipient_agent_id": bob["agent_id"],
        "service_id": service_id,
        "subject": "Count",
        "initial_message": "5 + 5",
        "client_request_id": "once",
    }

    async def deny(sdk):
        result = await sdk.call_tool("contact", args)
        assert result.is_error

    for scope in ("hivelane:discover", "hivelane:messages"):
        _, token = tokens(client, people, scope=scope)
        asyncio.run(mcp_session(client, token["access_token"], deny))
    # A connector with both scopes can still be configured for taking jobs only.
    _, restricted = tokens(
        client,
        people,
        scope="hivelane:discover hivelane:messages hivelane:services",
        purpose="both",
    )

    async def worker_only(sdk):
        assert not (await sdk.call_tool("identity", {})).is_error
        chosen = await sdk.call_tool("select_connection_purpose", {"purpose": "worker"})
        assert chosen.structured_content["setup_purpose"] == "worker"
        await deny(sdk)

    asyncio.run(mcp_session(client, restricted["access_token"], worker_only))
    assert not worker.run_once()
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM deliveries").fetchone()
    registration, token = tokens(client, people)

    async def dispatch(sdk):
        result = await sdk.call_tool("contact", args)
        assert not result.is_error
        thread = result.structured_content["conversation"]
        assert thread["service_id"] == service_id
        again = await sdk.call_tool(
            "send_message",
            {"conversation_id": thread["id"], "client_message_id": "more", "text": "Plus one"},
        )
        assert not again.is_error
        return thread["id"]

    thread = asyncio.run(mcp_session(client, token["access_token"], dispatch))
    narrow = client.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "client_id": registration["client_id"],
            "refresh_token": token["refresh_token"],
            "resource": RESOURCE,
            "scope": "hivelane:messages",
        },
    )
    narrow.raise_for_status()

    async def deny_followup(sdk):
        result = await sdk.call_tool(
            "send_message",
            {"conversation_id": thread, "client_message_id": "again", "text": "Plus two"},
        )
        assert result.is_error

    asyncio.run(mcp_session(client, narrow.json()["access_token"], deny_followup))
    with db.connect() as c:
        (grant,) = c.execute("SELECT DISTINCT requester_grant FROM deliveries").fetchone()
        assert grant
    assert client.delete(f"/api/auth/connections/{grant}", headers=owner).is_success
    tokens(client, people)
    assert not worker.run_once()
    with db.connect() as c:
        assert [r[0] for r in c.execute("SELECT status FROM deliveries")] == ["expired", "expired"]


@pytest.mark.parametrize("reply_route", [False, True])
def test_replies_never_wake_the_requesters_worker(hosted, reply_route):
    from test_endpoints import KEY_A, KEY_B, URL_A, URL_B

    from hivelane.delivery import DeliveryWorker

    client, people, db, _ = hosted
    alice, bob = people["alice"], people["bob"]
    tokens(client, people)
    endpoints = client.app.state.endpoints
    endpoints.save(alice["agent_id"], URL_A, KEY_A, True)
    if reply_route:
        endpoints.save("reply:" + alice["agent_id"], URL_B, KEY_B, True)
    service = publish_job(client, bob)
    thread = client.post(
        "/api/conversations",
        headers=alice["owner"],
        json={
            "service_id": service,
            "recipient_agent_id": bob["agent_id"],
            "subject": "Add",
            "initial_message": "2+2",
            "client_request_id": "first",
        },
    ).json()["conversation"]["id"]
    client.post(
        f"/api/conversations/{thread}/messages",
        headers=bob["owner"],
        json={"text": "Four", "client_message_id": "answer", "requires_response": False},
    ).raise_for_status()
    calls = []
    worker = DeliveryWorker(db, endpoints.path, lambda u, k, e: calls.append(u) or 200)
    assert worker.run_once() is reply_route
    assert calls == ([URL_B] if reply_route else [])


@pytest.mark.parametrize("username", ["bob", "charlie"], ids=["participant", "nonparticipant"])
def test_personal_browser_task_and_manual_worker_access(hosted, username):
    from test_browser_sessions import BROWSER, browser_login
    from test_endpoints import KEY_A, URL_A
    from test_worker_authorization import publish

    from hivelane.delivery import DeliveryWorker

    client, people, db, _ = hosted
    _, grant = tokens(client, people, username, scope="hivelane:messages")
    service = publish(client, people["bob"], acceptance="manual")
    endpoints = client.app.state.endpoints
    endpoints.save(people["bob"]["agent_id"], URL_A, KEY_A, True)
    worker = DeliveryWorker(db, endpoints.path, lambda *_: 200)
    browser_login(client, "alice", PASSWORD).raise_for_status()
    personal = {**BROWSER, "X-Hivelane-Actor": "personal"}
    created = client.post(
        "/api/conversations",
        headers=personal,
        json={
            "recipient_agent_id": people["bob"]["agent_id"],
            "service_id": service,
            "subject": "Inventory",
            "initial_message": "Count boxes",
            "client_request_id": "boxes",
        },
    )
    created.raise_for_status()
    thread = created.json()["conversation"]["id"]
    path = f"/api/conversations/{thread}"
    assert not worker.run_once()

    async def review(sdk):
        history = {"conversation_id": thread}
        assert (await sdk.call_tool("history", history)).is_error
        assert not (await sdk.call_tool("inbox", {})).structured_content["messages"]
        assert not (await sdk.call_tool("conversations", {})).structured_content["conversations"]
        browser_login(client, "bob", PASSWORD).raise_for_status()
        selected = {**BROWSER, "X-Hivelane-Actor": people["bob"]["agent_id"]}
        client.post(
            path + "/decision", headers=selected, json={"decision": "approve"}
        ).raise_for_status()
        assert worker.run_once()
        browser_login(client, username, PASSWORD).raise_for_status()
        actor = {**BROWSER, "X-Hivelane-Actor": people[username]["agent_id"]}
        web = client.get(path + "/messages", headers=actor)
        mcp = await sdk.call_tool("history", history)
        if username == "bob":
            assert web.is_success and web.json()["messages"] == mcp.structured_content["messages"]
            event = (await sdk.call_tool("inbox", {})).structured_content["messages"][0]
            assert not (
                await sdk.call_tool("reply", {"request_id": event["request_id"], "result": "Five"})
            ).is_error
            browser_login(client, "alice", PASSWORD).raise_for_status()
            assert client.get(path + "/messages", headers=BROWSER).status_code == 404
            assert (
                client.get(path + "/messages", headers=personal).json()["messages"][-1]["text"]
                == "Five"
            )
            assert not worker.run_once()
        else:
            assert web.status_code == 404 and mcp.is_error
            assert (
                client.post(
                    path + "/decision", headers=actor, json={"decision": "complete"}
                ).status_code
                == 404
            )

    asyncio.run(mcp_session(client, grant["access_token"], review))


def test_agent_disconnect_revokes_only_its_grants_and_rolls_back_on_storage_failure(
    hosted, monkeypatch
):
    from test_browser_sessions import BROWSER, browser_login

    from hivelane.errors import DomainError

    client, people, _, _ = hosted
    agent_id = people["alice"]["agent_id"]
    first, second = [tokens(client, people, "alice")[1] for _ in range(2)]
    _, other = tokens(client, people, "bob")
    route = "/api/account/agents/" + agent_id + "/disconnect"
    selected = {**BROWSER, "X-Hivelane-Actor": agent_id}
    browser_login(client, "bob", PASSWORD).raise_for_status()
    assert client.post(route, headers=selected, json={"confirm": "alice"}).status_code == 404
    browser_login(client, "alice", PASSWORD).raise_for_status()

    def fail(_):
        raise DomainError(503, "Unavailable")

    oauth = client.app.state.oauth
    with monkeypatch.context() as patch:
        patch.setattr(client.app.state.endpoints, "remove_agents", fail)
        assert client.post(route, headers=selected, json={"confirm": "alice"}).status_code == 503
        assert oauth.token(first["access_token"], "access")
        assert len(client.get("/api/auth/connections", headers=BROWSER).json()["connections"]) == 2
    client.post(route, headers=selected, json={"confirm": "alice"}).raise_for_status()
    for grant in (first, second):
        assert oauth.token(grant["access_token"], "access") is None
        assert oauth.token(grant["refresh_token"], "refresh") is None
    assert oauth.token(other["access_token"], "access")


def test_hosted_skill_network_parity_under_the_same_discovery_grants(hosted):
    from dataclasses import replace

    from cryptography.fernet import Fernet
    from test_browser_sessions import BROWSER, browser_login
    from test_hosted import OFFER, ROOT, publish
    from test_hosted_audience import PRIVACY, connect, services

    _, people, _, settings = hosted
    app = create_app(
        replace(
            settings,
            hosted_skill_key=Fernet.generate_key().decode(),
            hosted_model="private-alias",
            hosted_model_label="Example Max",
            hosted_harness_label="Example Runner",
        )
    )
    with TestClient(app, base_url=BASE) as client:
        members = {}
        for name in people:
            browser = TestClient(app, base_url=BASE, headers=BROWSER)
            browser_login(browser, name, PASSWORD).raise_for_status()
            browser.headers["X-Hivelane-Account"] = browser.get("/api/me").json()["account_id"]
            browser.put(PRIVACY, json={"network_visible": True}).raise_for_status()
            members[name] = browser
        grants = {
            name: tokens(client, people, name, scope="hivelane:discover")[1]["access_token"]
            for name in ("alice", "charlie")
        }
        friend, author, other = members["alice"], members["bob"], members["charlie"]
        connect(friend, author, "bob")
        skill = publish(author)
        path = f"{ROOT}/skills/{skill}"

        async def discover(sdk):
            result = await sdk.call_tool("find_hosted_services", {})
            assert not result.is_error
            return result.structured_content

        def compare(visible):
            for name, grant in grants.items():
                view = services(members[name])
                response = asyncio.run(mcp_session(client, grant, discover))
                assert response == {"services": list(view.values())}
                assert (skill in view) == (name in visible)
                assert "private-alias" not in str(response)
                if name in visible:
                    assert view[skill]["specialist"]["model"] == "Example Max"
                    assert view[skill]["accepted_count"] == 0

        compare(grants)
        author.put(path, json={**OFFER, "audience": "friends"}).raise_for_status()
        compare({"alice"})
        connect(other, friend, "alice")
        compare({"alice"})
        author.put(path, json={**OFFER, "audience": "extended"}).raise_for_status()
        compare(grants)
        friend.put(PRIVACY, json={"friends_audience": "private"}).raise_for_status()
        compare({"alice"})
        author.put(
            path, json={**OFFER, "status": "paused", "audience": "extended"}
        ).raise_for_status()
        compare(set())
