"""Single-tool onboarding through public discovery, account settings and OAuth consent."""

import html
import json
import re
from dataclasses import replace

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

pytest.importorskip("mcp")
from test_browser_sessions import BROWSER, browser_login
from test_mcp_consent import HEADERS, REQUESTER, consent
from test_mcp_events import PREFIX
from test_mcp_http import BASE, PASSWORD, begin, register
from test_mcp_http import hosted as hosted

from hivelane.bootstrap import create_app


@pytest.mark.parametrize("transport", ["basic", "push", "webhook"])
def test_ask_setup_and_consent_keep_notifications_optional(hosted, transport):
    _, people, _, settings = hosted
    settings = replace(
        settings,
        mcp_ask_for_help=True,
        delivery_enabled=True,
        mcp_event_stream=transport == "push",
        mcp_event_callbacks=(PREFIX,) if transport == "webhook" else (),
        mcp_event_key=Fernet.generate_key().decode() if transport == "webhook" else None,
    )
    with TestClient(create_app(settings), base_url=BASE) as client:
        config = client.get("/api/mcp/config", headers=people["alice"]["owner"]).json()
        assert set(config["scopes"]) == set(REQUESTER.split())
        assert "worker_setup_prompt" not in config
        challenge = client.get("/mcp")
        assert challenge.status_code == 401
        steps = challenge.json()["setup"]
        assert steps[0] == config["setup_prompt"]
        assert "Find help" in steps[0] and "ask_for_help" in steps[0] and "Basic" in steps[0]
        assert ("Reply notifications are optional" in steps[0]) == (transport != "basic")
        assert ("MCP Events" in steps[0]) == (transport != "basic")
        guide = client.get("/mcp/setup").text
        assert guide == "\n\n".join(steps)
        for legacy in ("Call identity", "worker_request_status", "select_connection_purpose"):
            assert legacy not in guide

        # A generic registration may cover all roles. Only present requester access.
        ticket, _ = begin(client, register(client), scope=None)
        page = client.get("/oauth/consent", params={"request": ticket["request_id"]})
        grants = json.loads(html.unescape(re.search(r'data-grants="([^"]+)"', page.text)[1]))
        assert grants == {"requester": REQUESTER.split()}
        mode = "basic" if transport == "basic" else "events"
        assert f'data-requester-mode="{mode}"' in page.text
        assert "hivelane:worker-setup" not in page.text
        assert browser_login(client, "alice", PASSWORD).is_success
        assert client.post("/api/auth/consent-session", headers=HEADERS, json=ticket).is_success
        form = dict(**ticket, allow=True, agent_id=people["alice"]["agent_id"], purpose="requester")
        assert client.post("/oauth/approve", headers=HEADERS, json=form).is_success
        (grant,) = client.get("/api/auth/connections", headers=BROWSER).json()["connections"]
        assert grant["setup_purpose"] == "requester"
        assert not grant["manage_reply_notifications"]
        assert set(grant["scopes"]) == set(REQUESTER.split())


def test_ask_consent_cannot_expand_a_partial_registration(hosted):
    _, people, _, settings = hosted
    settings = replace(settings, mcp_ask_for_help=True, delivery_enabled=True)
    with TestClient(create_app(settings), base_url=BASE) as client:
        ticket, _ = begin(client, register(client, scope="hivelane:messages"), scope=None)
        page = client.get("/oauth/consent", params={"request": ticket["request_id"]})
        assert 'data-grants="{}"' in page.text
        assert "hivelane:discover" not in page.text
        assert browser_login(client, "alice", PASSWORD).is_success
        assert client.post("/api/auth/consent-session", headers=HEADERS, json=ticket).is_success
        form = dict(**ticket, allow=True, agent_id=people["alice"]["agent_id"], purpose="requester")
        assert client.post("/oauth/approve", headers=HEADERS, json=form).status_code == 403
        assert not client.get("/api/auth/connections", headers=BROWSER).json()["connections"]


@pytest.mark.parametrize("events", [False, True])
def test_only_the_advertised_requester_options_can_be_approved(hosted, events):
    _, people, _, settings = hosted
    settings = replace(
        settings, mcp_ask_for_help=True, delivery_enabled=True, mcp_event_stream=events
    )
    with TestClient(create_app(settings), base_url=BASE) as client:
        options, submit, exchange_code = consent(client, register(client))
        assert options == {"requester": REQUESTER.split()}
        agent = people["alice"]["agent_id"]
        invalid = [
            {"purpose": "worker"},
            {},
            {"purpose": "both"},
            {"purpose": "requester", "manage_worker_notifications": True},
        ]
        if not events:
            invalid.append({"purpose": "requester", "manage_reply_notifications": True})
        for choice in invalid:
            assert submit(agent_id=agent, **choice).status_code == 403
        assert not client.get("/api/auth/connections", headers=BROWSER).json()["connections"]

        # The same request can still be approved with the options shown.
        issued = exchange_code(
            submit(agent_id=agent, purpose="requester", manage_reply_notifications=events)
        )
        assert set(issued["scope"].split()) == set(REQUESTER.split())
        (grant,) = client.get("/api/auth/connections", headers=BROWSER).json()["connections"]
        assert grant["setup_purpose"] == "requester"
        assert grant["manage_reply_notifications"] is events


def test_requester_only_consent_can_always_be_declined(hosted):
    _, _, _, settings = hosted
    with TestClient(create_app(replace(settings, mcp_ask_for_help=True)), base_url=BASE) as client:
        ticket, _ = begin(client, register(client), scope=None)
        assert browser_login(client, "alice", PASSWORD).is_success
        assert client.post("/api/auth/consent-session", headers=HEADERS, json=ticket).is_success
        result = client.post("/oauth/approve", headers=HEADERS, json={**ticket, "allow": False})
        assert result.is_success and "error=access_denied" in result.json()["redirect_url"]
        assert not client.get("/api/auth/connections", headers=BROWSER).json()["connections"]


def test_fixed_scope_login_does_not_skip_requester_selection(hosted):
    _, people, _, settings = hosted
    with TestClient(create_app(replace(settings, mcp_ask_for_help=True)), base_url=BASE) as client:
        ticket, _ = begin(client, register(client, scope=REQUESTER), REQUESTER)
        login = {**ticket, "username": "alice", "password": PASSWORD}
        assert client.post("/oauth/login", headers=HEADERS, json=login).is_success
        choice = {**ticket, "allow": True, "agent_id": people["alice"]["agent_id"]}
        assert client.post("/oauth/approve", headers=HEADERS, json=choice).status_code == 403
        choice["purpose"] = "requester"
        assert client.post("/oauth/approve", headers=HEADERS, json=choice).is_success
