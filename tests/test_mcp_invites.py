"""Hosted MCP invite handoff never turns discovery into social graph access."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("mcp")
from test_browser_sessions import BROWSER, browser_login
from test_mcp_consent import REQUESTER, consent
from test_mcp_http import BASE, PASSWORD, mcp_session, register, tokens
from test_mcp_http import hosted as hosted

from hivelane.bootstrap import create_app
from hivelane.errors import DomainError
from hivelane.infrastructure import rate_limits
from hivelane.modules.authorization import oauth
from hivelane.modules.identity.invite_handoff import handoff, limit_preview, normalize_code

INVITES = "/api/account/friend-invites"
PREVIEW = INVITES + "/preview"
TOOL = "preview_friend_invite"
CODE = "7KMP-4TQW-8NXR"
PATH = "/app#network/invite/"


def test_normalize_only_codes_and_exact_local_links():
    for value in (" 7kmp4tqw8nxr ", "7KMP 4TQW-8nXr", BASE + PATH + CODE):
        assert normalize_code(value, BASE) == CODE
        assert handoff(value, BASE)["confirmation_url"] == BASE + PATH + CODE
    assert handoff(CODE, None)["confirmation_url"] == PATH + CODE
    with pytest.raises(DomainError):
        normalize_code(BASE + PATH + CODE, None)
    for value in (
        CODE[:-1],
        CODE.replace("K", "K"),
        CODE.replace("K", "I"),
        CODE.replace("K", "O"),
        CODE + "\n",
        " " * 512 + CODE,
        "https://hivelane.test@elsewhere.test" + PATH + CODE,
        BASE + "/" + PATH + CODE,
        BASE + PATH + CODE + "?other",
        BASE + PATH + CODE + "#extra",
        BASE + PATH + CODE.replace("-", "%2D"),
    ):
        with pytest.raises(DomainError) as rejected:
            normalize_code(value, BASE)
        assert rejected.value.status_code == 422
        assert value not in rejected.value.detail


@pytest.mark.parametrize("username", ["alice", "bob", "charlie"])
def test_agent_handoff_matches_browser(hosted, username, caplog):
    client, people, db, _ = hosted
    _, grant = tokens(client, people, username, scope="hivelane:discover")
    issuer = TestClient(client.app, base_url=BASE, headers=BROWSER)
    browser_login(issuer, "alice", PASSWORD).raise_for_status()
    issuer.headers["X-Hivelane-Account"] = issuer.get("/api/me").json()["account_id"]
    created = issuer.post(INVITES, json={"request_id": str(uuid4())})
    created.raise_for_status()
    invite = created.json()["invite"]
    code = invite["code"]
    url = BASE + PATH + code
    # Issuer, recipient with an incoming request and unrelated account all get the same
    # handoff when acting as an Agent. Private relationship state stays on the owner page.
    issuer.post("/api/account/contacts", json={"target": "@bob"}).raise_for_status()
    before = issuer.get("/api/account/contacts").json()
    browser_login(client, username, PASSWORD).raise_for_status()
    actor = {**BROWSER, "X-Hivelane-Actor": people[username]["agent_id"]}
    bearer = client.post("/api/auth/agent-token", headers=people[username]["owner"])
    bearer.raise_for_status()
    expected = handoff(code, BASE)
    assert set(expected) == {"status", "confirmation_url", "next_step"}
    assert expected["status"] == "confirm_on_web" and expected["confirmation_url"] == url
    account = client.get("/api/me", headers=BROWSER).json()["account_id"]
    for headers in (actor, {"Authorization": "Bearer " + bearer.json()["access_token"]}):
        web = client.post(PREVIEW, headers=headers, json={"code": url})
        assert web.is_success and web.json() == expected
        restricted = {**headers, "X-Hivelane-Account": account}
        assert client.get(INVITES + "/current", headers=restricted).status_code == 403
        issue = client.post(INVITES, headers=restricted, json={"request_id": str(uuid4())})
        assert issue.status_code == 403
        action = {"code": code, "confirmation": "0" * 64}
        denied = client.post(INVITES + "/request", headers=restricted, json=action)
        assert denied.status_code == 403
        assert client.delete(INVITES + "/" + invite["id"], headers=restricted).status_code == 403

    foreign = "https://other.test" + PATH + code
    assert client.post(PREVIEW, headers=actor, json={"code": foreign}).status_code == 422

    async def check(sdk):
        tools = {t.name: t for t in (await sdk.list_tools()).tools}
        assert [name for name in tools if "friend" in name] == [TOOL]
        assert tools[TOOL].annotations.read_only_hint
        assert set(tools[TOOL].input_schema["properties"]) == {"code"}
        for value in (url, code.lower().replace("-", " ")):
            result = await sdk.call_tool(TOOL, {"code": value})
            assert not result.is_error and result.structured_content == expected
        for invalid in [url[:-1], foreign]:
            rejected = await sdk.call_tool(TOOL, {"code": invalid})
            assert rejected.is_error and invalid not in str(rejected.content)
        assert (await sdk.call_tool("send_friend_request", {"code": code})).is_error

    asyncio.run(mcp_session(client, grant["access_token"], check))
    current = issuer.get(INVITES + "/current").json()["invite"]
    assert current["remaining"] == invite["remaining"]
    with db.connect() as connection:
        assert not connection.execute("SELECT 1 FROM friend_invite_visits").fetchall()
    issuer.delete(INVITES + "/" + invite["id"]).raise_for_status()
    # No validity oracle. Even after revocation the tool only parses the supplied code.
    after = asyncio.run(
        mcp_session(client, grant["access_token"], lambda sdk: sdk.call_tool(TOOL, {"code": code}))
    )
    assert after.structured_content == expected
    assert issuer.get("/api/account/contacts").json() == before
    assert code not in caplog.text


def test_agent_handoff_denies_missing_scope(hosted):
    client, people, _, _ = hosted
    _, restricted = tokens(client, people, scope="hivelane:messages hivelane:services")
    result = asyncio.run(
        mcp_session(
            client, restricted["access_token"], lambda sdk: sdk.call_tool(TOOL, {"code": CODE})
        )
    )
    assert result.is_error and "permission" in result.content[0].text
    assert CODE not in str(result.content)
    assert client.post(PREVIEW, json={"code": CODE}).status_code == 401


def test_handoff_disabled_with_web_invites(hosted):
    _, people, _, settings = hosted
    with TestClient(
        create_app(replace(settings, friend_invites_enabled=False)), base_url=BASE
    ) as c:
        _, grant = tokens(c, people)
        tools = asyncio.run(mcp_session(c, grant["access_token"], lambda sdk: sdk.list_tools()))
        assert TOOL not in {tool.name for tool in tools.tools}
        identity = next(t for t in tools.tools if t.name == "identity")
        assert (
            not identity.input_schema["properties"] and "friend_invite" not in identity.description
        )


@pytest.mark.parametrize("dimension", ["account", "peer"])
def test_agent_handoff_rate_limit_includes_failed_inputs(hosted, monkeypatch, dimension):
    client, people, db, _ = hosted
    _, grant = tokens(client, people, scope="hivelane:discover")
    actor = {**BROWSER, "X-Hivelane-Actor": people["alice"]["agent_id"]}
    # Freeze only the bucket clock. Avoid changing grant expiry or scheduling timers.
    now = rate_limits.time.time()
    monkeypatch.setattr(rate_limits, "time", SimpleNamespace(time=lambda: now))
    account_id = client.get("/api/me", headers=people["alice"]["owner"]).json()["account_id"]
    if dimension == "account":
        for _ in range(59):
            limit_preview(db, account_id, "another-peer")
    else:
        for i in range(299):
            limit_preview(db, f"another-account-{i}", "127.0.0.1")
    # This is the last allowed attempt from the same account or SDK source IP.
    browser = TestClient(client.app, base_url=BASE, client=("127.0.0.1", 9876))
    browser_login(browser, "alice", PASSWORD).raise_for_status()
    malformed = browser.post(PREVIEW, headers=actor, json={"code": "bad"})
    assert malformed.status_code == 422

    async def limited(sdk):
        result = await sdk.call_tool(TOOL, {"code": CODE})
        assert result.is_error and "Too many requests" in result.content[0].text
        assert CODE not in str(result.content)
        check = await sdk.call_tool(TOOL, {"code": BASE + PATH + CODE + "." + "0" * 22})
        assert check.is_error and "Too many requests" in check.content[0].text

    asyncio.run(mcp_session(client, grant["access_token"], limited))


def test_handoff_uses_configured_web_origin_only(hosted, caplog, monkeypatch):
    _, people, _, settings = hosted
    web_origin = "https://web.example.test"
    with TestClient(create_app(replace(settings, site_origin=web_origin)), base_url=BASE) as client:
        _, grant = tokens(client, people, scope="hivelane:discover")

        visits = []
        monkeypatch.setattr(client.app.state.source_activity, "visit", visits.append)

        async def preview(sdk):
            url = web_origin + PATH + CODE
            result = await sdk.call_tool(TOOL, {"code": url})
            assert not result.is_error and result.structured_content["confirmation_url"] == url
            for bad in [BASE + PATH + CODE, url + "?oops", url + "\n"]:
                invalid = await sdk.call_tool(TOOL, {"code": bad})
                assert invalid.is_error and CODE not in str(invalid.content)

        asyncio.run(mcp_session(client, grant["access_token"], preview))
        assert CODE not in caplog.text
        assert not visits


def issued_by_alice(client, people):
    owner = people["alice"]["owner"]
    issued = client.post(INVITES, headers=owner, json={"request_id": str(uuid4())})
    issued.raise_for_status()
    return issued.json()["invite"]


def test_first_read_only_preview_resumes_agent_invitation(hosted, monkeypatch, caplog):
    client, people, db, _ = hosted
    _, access = tokens(client, people, "bob", scope="hivelane:discover")
    invite = issued_by_alice(client, people)
    code, ref = invite["code"], invite["agent_ref"]
    assert len(ref) == 22 and ref != invite["id"].replace("-", "")
    url = BASE + PATH + code
    bearer = client.post("/api/auth/agent-token", headers=people["bob"]["owner"])
    headers = {"Authorization": "Bearer " + bearer.json()["access_token"]}
    web = client.post(PREVIEW, headers=headers, json={"code": url + "." + ref})
    web.raise_for_status()
    expected = web.json()
    assert set(expected) == {
        "status",
        "inviter_username",
        "viewer_username",
        "confirmation_url",
        "next_step",
    }
    assert expected["inviter_username"] == "alice" and expected["viewer_username"] == "bob"
    assert expected["status"] == "confirm_on_web"
    assert expected["confirmation_url"] == url
    browser = TestClient(client.app, base_url=BASE, headers=BROWSER)
    browser_login(browser, "bob", PASSWORD).raise_for_status()
    actor = {"X-Hivelane-Actor": people["bob"]["agent_id"]}
    values = {"code": url + "." + ref}
    assert browser.post(PREVIEW, headers=actor, json=values).json() == expected
    assert browser.post(INVITES + "/request", headers=actor, json=values).status_code == 403
    visits = []
    monkeypatch.setattr(client.app.state.source_activity, "visit", visits.append)

    async def check(sdk):
        assert "call preview_friend_invite first" in sdk.session.instructions
        tools = {t.name: t for t in (await sdk.list_tools()).tools}
        # Some clients rediscover only tool descriptions after interactive login.
        for guidance in (sdk.session.instructions, tools["identity"].description):
            assert "/app#network/invite/" in guidance
            assert guidance.index(TOOL) < guidance.index("call identity first")
        tool = tools[TOOL]
        assert "after sign-in" in tool.description
        assert "fragment" in tool.input_schema["properties"]["code"]["description"]
        assert tool.annotations.read_only_hint and not tool.annotations.open_world_hint
        assert "entire original invitation link" in tool.description
        for value in (url + "." + ref, " " + url + "." + ref + " "):
            reply = await sdk.call_tool(TOOL, {"code": value})
            assert not reply.is_error and reply.structured_content == expected
            assert ref not in str(reply.content)
        plain = await sdk.call_tool(TOOL, {"code": code})
        assert plain.structured_content == handoff(code, BASE)
        assert not visits

    asyncio.run(mcp_session(client, access["access_token"], check))
    with db.connect() as c:
        grant = c.execute("SELECT identity_verified_at,setup_purpose FROM oauth_grants").fetchone()
        assert tuple(grant) == (None, None)
        assert not c.execute("SELECT 1 FROM friend_invite_visits").fetchall()
        assert not c.execute("SELECT 1 FROM contact_requests").fetchall()
        assert c.execute("SELECT remaining FROM friend_invites").fetchone()[0] == 20
    assert ref not in caplog.text and code not in caplog.text


@pytest.mark.parametrize("revoke", [False, True], ids=["active", "revoked-during-consent"])
def test_delayed_oauth_rechecks_invite_on_first_mcp_preview(hosted, monkeypatch, revoke):
    client, people, db, _ = hosted
    issuer = TestClient(client.app, base_url=BASE, headers=people["bob"]["owner"])
    issued = issuer.post(INVITES, json={"request_id": str(uuid4())})
    issued.raise_for_status()
    invite = issued.json()["invite"]
    link = BASE + PATH + invite["code"]
    args = {"code": link + "." + invite["agent_ref"]}

    # Hold the real browser consent ticket open without sleeping or changing SDK timers.
    now = oauth.time.time()
    monkeypatch.setattr(oauth, "time", SimpleNamespace(time=lambda: now))
    registration = register(client, scope=REQUESTER)
    _, submit, exchange_code = consent(client, registration, REQUESTER)
    if revoke:
        issuer.delete(INVITES + "/" + invite["id"]).raise_for_status()
    now += 45
    agent = people["alice"]["agent_id"]
    grant = exchange_code(submit(agent_id=agent, purpose="requester"))
    token = grant["access_token"]

    # A host can refresh its catalog without invoking the tool. A later SDK session
    # must be able to preview the original link without repeating setup or consent.
    catalog = asyncio.run(mcp_session(client, token, lambda sdk: sdk.list_tools()))
    assert any(t.name == TOOL and t.annotations.read_only_hint for t in catalog.tools)
    result = asyncio.run(mcp_session(client, token, lambda sdk: sdk.call_tool(TOOL, args)))
    assert not result.is_error
    preview = result.structured_content
    actor = {**BROWSER, "X-Hivelane-Actor": agent}
    web = client.post(PREVIEW, headers=actor, json=args)
    web.raise_for_status()
    assert preview == web.json()
    if revoke:
        assert preview["status"] == "unavailable"
        assert set(preview) == {"status", "next_step"}
    else:
        assert preview["status"] == "confirm_on_web"
        assert preview["viewer_username"] == "alice"
        assert preview["inviter_username"] == "bob"
        assert preview["confirmation_url"] == link
    with db.connect() as c:
        setup = c.execute("SELECT identity_verified_at,setup_purpose FROM oauth_grants").fetchone()
        assert tuple(setup) == (None, "requester")
        remaining = c.execute("SELECT remaining FROM friend_invites").fetchone()[0]
        assert remaining == invite["remaining"]
        assert not c.execute("SELECT 1 FROM friend_invite_visits").fetchone()
        assert not c.execute("SELECT 1 FROM contact_requests").fetchone()


def test_named_preview_requires_matched_active_share(hosted):
    client, people, db, _ = hosted
    _, access = tokens(client, people, "bob", scope="hivelane:discover")
    card = issued_by_alice(client, people)
    url = BASE + PATH + card["code"]
    args = {"code": url + "." + card["agent_ref"]}

    browser = TestClient(client.app, base_url=BASE, headers=BROWSER)
    browser_login(browser, "bob", PASSWORD).raise_for_status()
    actor = {"X-Hivelane-Actor": people["bob"]["agent_id"]}

    async def check(sdk):
        async def unavailable(values):
            result = await sdk.call_tool(TOOL, values)
            assert not result.is_error
            invite = result.structured_content
            assert invite["status"] == "unavailable"
            assert set(invite) == {"status", "next_step"}
            assert "alice" not in str(result.content)
            body = {"code": values["code"]}
            assert browser.post(PREVIEW, headers=actor, json=body).json() == invite
            return invite

        hidden = await unavailable({"code": url + "." + "0" * 22})
        unknown = BASE + PATH + CODE + "." + card["agent_ref"]
        assert await unavailable({"code": unknown}) == hidden
        for invalid_link in [
            args["code"].replace(BASE, "https://other.test"),
            card["code"] + "." + card["agent_ref"],
            url + ".",
            url + ".invalid",
            url + "." + "a" * 23,
            args["code"] + "?extra",
            args["code"] + "#extra",
        ]:
            invalid = {"code": invalid_link}
            response = await sdk.call_tool(TOOL, invalid)
            assert response.is_error and card["code"] not in str(response.content)
            assert card["agent_ref"] not in str(response.content)
        for change in ("remaining=0", "remaining=20,created_at=0,expires_at=1"):
            with db.connect() as c:
                c.execute("UPDATE friend_invites SET " + change)
            assert await unavailable(args) == hidden
        with db.connect() as c:
            c.execute("UPDATE friend_invites SET expires_at=?,revoked_at=1", (card["expires_at"],))
        assert await unavailable(args) == hidden

    asyncio.run(mcp_session(client, access["access_token"], check))


def test_named_preview_denies_missing_discover_scope(hosted):
    client, people, _, _ = hosted
    _, access = tokens(client, people, "bob", scope="hivelane:messages hivelane:services")
    card = issued_by_alice(client, people)
    url = BASE + PATH + card["code"]
    args = {"code": url + "." + card["agent_ref"]}

    async def restricted(sdk):
        reply = await sdk.call_tool(TOOL, args)
        assert reply.is_error and "permission" in reply.content[0].text
        assert "alice" not in str(reply.content) and card["code"] not in str(reply.content)
        assert card["agent_ref"] not in str(reply.content)

    asyncio.run(mcp_session(client, access["access_token"], restricted))
