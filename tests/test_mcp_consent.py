"""Real browser-session and hosted MCP authorization against an isolated database."""

import asyncio
import html
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

pytest.importorskip("mcp")

from test_browser_sessions import BROWSER, browser_login
from test_mcp_http import BASE, CALLBACK, PASSWORD, begin, exchange, mcp_session, register
from test_mcp_http import hosted as hosted

HEADERS = {**BROWSER, "Origin": BASE}
REQUESTER = "hivelane:discover hivelane:messages"
WORKER = "hivelane:messages hivelane:services"
BOTH = REQUESTER + " hivelane:services"
SETUP = "hivelane:worker-setup"


def consent(client, registration, scope=None):
    ticket, verifier = begin(client, registration, scope)
    page = client.get("/oauth/consent", params={"request": ticket["request_id"]})
    assert "Each service request reserves 1 credit" in page.text
    assert "MCP Events or register and verify webhooks" in page.text
    assert "Basic checks" in page.text and "Use separate Routines" not in page.text
    assert "<bdi>" + html.escape(registration["client_name"]) + "</bdi>" in page.text
    options = json.loads(html.unescape(re.search(r'data-grants="([^"]+)"', page.text)[1]))
    assert browser_login(client, "alice", PASSWORD).is_success
    assert client.post("/api/auth/consent-session", headers=HEADERS, json=ticket).is_success

    def submit(**values):
        return client.post(
            "/oauth/approve", headers=HEADERS, json={**ticket, "allow": True, **values}
        )

    def token(response):
        response.raise_for_status()
        callback = urlsplit(response.json()["redirect_url"])
        code = parse_qs(callback.query)["code"][0]
        result = exchange(client, registration, code, verifier)
        result.raise_for_status()
        return result.json()

    return options, submit, token


@pytest.mark.parametrize(
    ("name", "show_hint"),
    [
        ("Claude Code (plugin:hivelane:hivelane)", True),
        ("Claude Code (hivelane)", False),
        ("Claude Code (plugin:hivelane:hivelane) {{RESUME_HINT}}", False),
        ("Synthetic MCP host", False),
    ],
)
def test_plugin_resume_hint_before_authorization(hosted, name, show_hint):
    client, _, _, _ = hosted
    ticket, _ = begin(client, register(client, client_name=name), REQUESTER)
    page = client.get("/oauth/consent", params={"request": ticket["request_id"]})
    page.raise_for_status()
    assert ("send 繼續 (Continue) once" in page.text) is show_hint
    if show_hint:
        assert "return to the original Claude Code chat" in page.text
        assert "If it shows connected and your task is still waiting" in page.text
        assert "If work has resumed, skip this step." in page.text
        assert page.text.index("send 繼續") < page.text.index("Authorize this connection")
    grants = json.loads(html.unescape(re.search(r'data-grants="([^"]+)"', page.text)[1]))
    assert grants == {"requester": REQUESTER.split()}


@pytest.mark.parametrize(
    ("purpose", "expected", "jobs", "replies"),
    [
        ("requester", REQUESTER, False, True),
        ("worker", WORKER, False, False),
        ("both", BOTH, False, True),
        ("both", BOTH + " " + SETUP, True, True),
        ("both", BOTH + " " + SETUP, True, False),
    ],
)
def test_authorize_once_for_role_and_create_agent(hosted, purpose, expected, jobs, replies):
    client, people, _, _ = hosted
    client.app.state.worker_check.delivery_enabled = True
    registration = register(client)
    options, submit, exchange_code = consent(client, registration)
    assert set(options) == {"requester", "worker", "both"}
    assert options["requester"] == REQUESTER.split()
    assert options["worker"] == [*WORKER.split(), SETUP]
    choice = dict(
        new_agent_name="Bot G",
        purpose=purpose,
        manage_worker_notifications=jobs,
        manage_reply_notifications=replies,
    )
    token = exchange_code(submit(**choice))
    assert token["scope"] == expected
    assert submit(**choice).status_code == 403
    agents = client.get("/api/v1/identity/agents", headers=BROWSER).json()["agents"]
    assert len(agents) == 2
    (new_id,) = (row["id"] for row in agents if row["name"] == "Bot G")
    assert client.get("/api/me", headers=BROWSER).json()["agent_id"] == people["alice"]["agent_id"]
    (grant,) = client.get("/api/auth/connections", headers=BROWSER).json()["connections"]
    assert grant["setup_purpose"] == purpose and grant["agent_id"] == new_id

    async def use(sdk):
        identity = (await sdk.call_tool("identity", {})).structured_content
        assert identity["username"] == "alice" and identity["agent_name"] == "Bot G"
        assert identity["agent_id"] == new_id and identity["setup_purpose"] == purpose
        assert identity["granted_scopes"] == expected.split()
        assert "question" not in identity and "choices" not in identity
        assert not (await sdk.call_tool("select_connection_purpose", {"purpose": purpose})).is_error
        if purpose != "both":
            assert (await sdk.call_tool("select_connection_purpose", {"purpose": "both"})).is_error
        if purpose != "worker":
            reply = (await sdk.call_tool("reply_notification_status", {})).structured_content
            assert reply["can_configure"] is replies
            assert reply["setup_url"].endswith("/connection/" + new_id)
        if purpose != "requester":
            worker = (await sdk.call_tool("worker_request_status", {})).structured_content
            assert worker["can_configure"] is jobs and worker["can_manage_services"]
            assert worker["setup_url"].endswith("/worker/routine/" + new_id)
            assert not worker["communication_ready"]
        service = {
            "name": "Editing",
            "description": "Podcast editing",
            "tags": ["audio"],
            "active": False,
        }
        result = await sdk.call_tool("offer_service", service)
        assert result.is_error == (purpose == "requester")
        if not result.is_error:
            assert not result.structured_content["active"]
            assert (await sdk.call_tool("offer_service", {**service, "active": True})).is_error

    asyncio.run(mcp_session(client, token["access_token"], use))
    refreshed = client.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "client_id": registration["client_id"],
            "refresh_token": token["refresh_token"],
            "resource": BASE + "/mcp",
        },
    )
    assert refreshed.json()["scope"] == expected


@pytest.mark.parametrize("explicit", [False, True])
def test_client_registration_and_requested_scopes_bound_every_choice(hosted, explicit):
    client, people, _, _ = hosted
    registration = register(client) if explicit else register(client, scope=REQUESTER)
    options, submit, token = consent(client, registration, REQUESTER if explicit else None)
    assert options == {"requester": REQUESTER.split()}
    for role in ["worker", "both"]:
        assert submit(purpose=role, new_agent_name="Unapproved").status_code == 403
    assert submit(new_agent_name="Unapproved").status_code == 422
    assert (
        submit(
            purpose="requester", new_agent_name="Unapproved", manage_worker_notifications=True
        ).status_code
        == 403
    )
    own = people["alice"]["agent_id"]
    assert submit(agent_id=own, new_agent_name="Unapproved", purpose="requester").status_code == 422
    assert submit(agent_id=people["bob"]["agent_id"], purpose="requester").status_code == 403
    assert token(submit(agent_id=own, purpose="requester"))["scope"] == REQUESTER
    assert len(client.get("/api/v1/identity/agents", headers=BROWSER).json()["agents"]) == 1


def test_invalid_or_cancelled_consent_has_no_side_effects(hosted):
    client, _, _, _ = hosted
    registration = register(client, client_name="{{SCOPES}}<script>test()</script>")
    _, submit, _ = consent(client, registration)
    assert submit(new_agent_name="  ", purpose="both").status_code == 422
    assert (
        submit(
            new_agent_name="Unapproved", purpose="worker", manage_reply_notifications=True
        ).status_code
        == 403
    )
    assert submit(new_agent_name="Unapproved", purpose="both", allow=False).is_success
    assert not submit(new_agent_name="Unapproved", purpose="both").is_success
    assert len(client.get("/api/v1/identity/agents", headers=BROWSER).json()["agents"]) == 1
    assert not client.get("/api/auth/connections", headers=BROWSER).json()["connections"]


def test_only_completed_password_consent_logins_count(hosted):
    client, _, db, _ = hosted
    client.app.state.store.create_account("newbie", PASSWORD, "Initial setup")
    ticket, _ = begin(client, register(client))

    def login(username):
        return client.post(
            "/oauth/login",
            headers=HEADERS,
            json={**ticket, "username": username, "password": PASSWORD},
        )

    with db.connect() as c:
        baseline = c.execute("SELECT count(*) FROM login_event").fetchone()[0]
    assert login("newbie").status_code == 403  # Required password reset
    assert login("unknown").status_code == 401
    assert login("alice").is_success
    assert browser_login(client, "bob", PASSWORD).is_success
    for _ in range(2):
        assert client.post("/api/auth/consent-session", headers=HEADERS, json=ticket).is_success
    with db.connect() as c:
        events = c.execute(
            """SELECT username,kind,method FROM login_event e JOIN accounts a ON e.account_id=a.id
               ORDER BY e.rowid LIMIT -1 OFFSET ?""",
            (baseline,),
        )
        assert [tuple(r) for r in events] == [
            ("alice", "login", "password"),
            ("bob", "login", "password"),
        ]


def test_omitting_scopes_never_silently_enables_worker_registration(hosted):
    client, _, _, _ = hosted
    registration = register(client, scope=WORKER + " " + SETUP)
    ticket, verifier = begin(client, registration, None)
    login = client.post(
        "/oauth/login", headers=HEADERS, json={**ticket, "username": "alice", "password": PASSWORD}
    )
    choice = {**ticket, "allow": True, "agent_id": login.json()["agents"][0]["id"]}
    assert client.post("/oauth/approve", headers=HEADERS, json=choice).status_code == 422
    granted = client.post("/oauth/approve", headers=HEADERS, json={**choice, "purpose": "worker"})
    code = parse_qs(urlsplit(granted.json()["redirect_url"]).query)["code"][0]
    assert exchange(client, registration, code, verifier).json()["scope"] == WORKER


def test_cached_requester_client_cannot_elevate_at_authorization(hosted):
    client, _, _, _ = hosted
    registration = register(client, scope=REQUESTER)
    response = client.get(
        "/authorize",
        params={
            "client_id": registration["client_id"],
            "redirect_uri": CALLBACK,
            "response_type": "code",
            "code_challenge": "a" * 43,
            "code_challenge_method": "S256",
            "resource": BASE + "/mcp",
            "scope": BOTH,
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    redirect = urlsplit(response.headers["location"])
    assert redirect.netloc == urlsplit(CALLBACK).netloc
    assert parse_qs(redirect.query)["error"] == ["invalid_scope"]


def test_two_modes_before_consent_without_mandatory_webhooks(hosted):
    client, people, *_ = hosted
    config = client.get("/api/mcp/config", headers=people["alice"]["owner"]).json()
    assert "MCP Events" in config["scopes"]["hivelane:worker-setup"]
    assert "Basic" in config["setup_prompt"] and "MCP Events" in config["setup_prompt"]
    assert "worker setup" in config["worker_setup_prompt"]
    assert "MCP Events" in config["worker_setup_prompt"]
    assert "only if you can register the webhook" not in config["worker_setup_prompt"]
