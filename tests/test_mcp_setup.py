"""A new host can discover setup without sending an invitation or opening a grant."""

import asyncio
import json
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("mcp")
from test_mcp_http import BASE, RESOURCE, mcp_session, tokens
from test_mcp_http import hosted as hosted

from hivelane.bootstrap import create_app
from hivelane.config import Settings


def test_anonymous_setup_discovery(hosted):
    client, people, db, _ = hosted
    invite = client.post(
        "/api/account/friend-invites",
        headers=people["alice"]["owner"],
        json={"request_id": str(uuid4())},
    ).json()["invite"]
    guide = RESOURCE + "/setup"
    metadata_path = "/.well-known/oauth-protected-resource/mcp"
    private = invite["code"] + "." + invite["agent_ref"]
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    attempts = [
        client.get("/mcp"),
        client.post("/mcp", json=body),
        client.post(
            "/mcp?next=https://untrusted.example",
            headers={"X-Forwarded-Host": "untrusted.example"},
            json={
                **body,
                "method": "tools/call",
                "params": {"name": "preview_friend_invite", "arguments": {"code": private}},
            },
        ),
    ]
    for response in attempts:
        assert response.status_code == 401
        challenge = response.headers["www-authenticate"]
        assert challenge.startswith("Bearer ")
        assert f'resource_metadata="{BASE}{metadata_path}"' in challenge
        assert response.json()["error"] == "invalid_token"
        assert response.json()["error_description"] == "Authentication required"
        assert response.json()["error_uri"] == guide
        assert "person using this host" in response.json()["setup"][0]
        assert response.content == attempts[0].content
        assert int(response.headers["content-length"]) == len(response.content)
        assert not response.headers.get("set-cookie")
    protected = client.get(metadata_path).json()
    issuer = client.get("/.well-known/oauth-authorization-server").json()
    assert protected["resource"] == RESOURCE
    assert protected["resource_documentation"] == issuer["service_documentation"] == guide
    instructions = client.get(guide)
    assert instructions.status_code == 200
    assert instructions.text == "\n\n".join(attempts[0].json()["setup"])
    assert instructions.headers["content-type"].startswith("text/plain")
    assert not instructions.headers.get("set-cookie")
    for response in [instructions, *attempts]:
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        for value in ["alice", invite["code"], invite["agent_ref"], "untrusted.example"]:
            assert value not in response.text
        for step in (
            "native approval controls",
            "Sharing a link does not grant permission",
            "claude mcp list",
            "AskUserQuestion",
            "Only on approval",
            "claude mcp add --transport http --scope local hivelane " + RESOURCE,
            "claude mcp login hivelane",
            "interactive terminal in the same directory",
            "Do not run login in a non-interactive shell",
            "ToolSearch in this same chat",
            "does not prove this chat loaded them",
            "/reload-plugins",
            "codex mcp list",
            "codex mcp add hivelane --url " + RESOURCE,
            BASE + "/app#network/invite/",
            "remove the dot and private suffix",
            "codex mcp login hivelane",
            "Find help",
            "preview_friend_invite",
            "confirmation_url",
            "Send friend request",
            "Accept",
        ):
            assert step in response.text
    with db.connect() as c:
        for table in ("oauth_grants", "friend_invite_visits", "contact_requests"):
            assert not c.execute(f"SELECT 1 FROM {table}").fetchall()
        assert (
            c.execute("SELECT remaining FROM friend_invites").fetchone()[0] == invite["remaining"]
        )


def test_setup_respects_auth_and_feature_boundaries(tmp_path):
    local = "http://127.0.0.1:8132"
    settings = Settings(data_dir=tmp_path, mcp_public_url=local, friend_invites_enabled=False)
    with TestClient(create_app(settings), base_url=local) as client:
        for path in ("/mcp", "/mcp/setup"):
            response = client.get(path)
            assert "codex mcp add hivelane --url " + local + "/mcp" in response.text
            assert "preview_friend_invite" not in response.text
            assert "friend" not in response.text.lower()
            assert (
                client.get(path, headers={"Origin": "https://untrusted.example"}).status_code == 403
            )
        invalid = client.post("/mcp", headers={"Authorization": "Bearer revoked"}, json={})
        assert (
            invalid.status_code == 401
            and "resource_metadata" in invalid.headers["www-authenticate"]
        )
        assert "codex mcp" not in invalid.text and "revoked" not in invalid.text
        assert "claude mcp" not in invalid.text
        assert client.get("/mcp/setup/other").status_code == 404
    separate = replace(settings, friend_invites_enabled=True, site_origin="https://web.example")
    with TestClient(create_app(separate), base_url=local) as client:
        guide = client.get("/mcp/setup").text
        assert "https://web.example/app#network/invite/" in guide
        assert local + "/app" not in guide
        assert "codex mcp add hivelane --url " + local + "/mcp" in guide
    with TestClient(create_app(replace(settings, mcp_public_url=None))) as client:
        assert client.get("/mcp/setup").status_code == 404


@pytest.mark.parametrize("push", [False, True])
def test_first_contact_does_not_assume_host_support_or_consent(tmp_path, push):
    origin = "http://127.0.0.1:8132"
    config = Settings(
        data_dir=tmp_path, mcp_public_url=origin, delivery_enabled=True, mcp_event_stream=push
    )
    with TestClient(create_app(config), base_url=origin) as client:
        guide = client.get("/mcp/setup").text
        for agent in ("claude-code", "codex", "unknown"):
            response = client.post(
                "/mcp",
                headers={"User-Agent": agent},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"clientInfo": {"name": agent, "version": "1"}},
                },
            )
            assert response.status_code == 401
            assert response.headers["www-authenticate"].startswith("Bearer ")
            assert "\n\n".join(response.json()["setup"]) == guide
        assert "Get permission before changing settings" in guide
        claude = guide.split("In Claude Code,", 1)[1].split("In Codex CLI", 1)[0]
        plugin, direct = claude.split("Without the plugin,", 1)
        assert "let it load automatically" in plugin
        assert "Do not add another server" in plugin
        assert "Before ending the turn" in plugin
        assert plugin.index("/mcp sign-in") < plugin.index("shows connected")
        assert "if the task is still idle, send Continue (繼續) once in this same chat" in plugin
        assert "Do not ask again if work has resumed" in plugin
        assert "Never repeat an order" in plugin
        assert "claude mcp add" not in plugin and "/reload-plugins" not in plugin
        assert "claude mcp add" in direct and "Continue (繼續)" not in direct
        assert claude.index("ToolSearch") < claude.index("native MCP reload action")
        assert "If available and authorized, use it once" in claude
        assert "/reload-plugins is a user command" in claude
        assert "Do not run it via Skill, Bash or simulated input" in claude
        assert "After sign-in or reload, check tools again in this chat" in claude
        assert "without asking for a follow-up message" in claude
        assert claude.index("report the blocker and stop") < claude.index("manual recovery")
        assert "--force" not in claude
        assert "call identity first in this chat" in guide
        assert "without resending" in guide
        assert "Never poll alongside a subscription" in guide
        assert ("Replies to my tasks" in guide) == push
        assert ("McpEvents" in guide) == push
        if push:
            assert guide.index("Prefer native MCP Events") < guide.index("Use Basic only")
            assert "when identity offers a matching mode" in guide
        else:
            assert "This server offers Basic" in guide


def test_plugin_requester_permissions_are_optional_exact_local_and_reviewable(hosted):
    client, people, _, _ = hosted
    discovery = client.get("/mcp").json()["setup"]
    (step,) = [s for s in discovery if "Exact project rules (merge only): " in s]
    assert step in client.get("/mcp/setup").text
    explanation, payload = step.split("Exact project rules (merge only): ")
    for text in (
        "trusted plugin:hivelane:hivelane connection to this exact URL",
        "Skip for invitations, direct MCP connections",
        "Default to individual prompts",
        "contact and send_message may spend Credits",
        "not a budget cap",
        "OAuth and event subscription approvals remain separate",
        "explicit opt-in",
        "re-read .claude/settings.local.json locally after installation",
        "Never replace the file",
        "Preserve enabledPlugins, ask, deny",
        "skip the edit and continue normal setup",
    ):
        assert text in explanation
    requested = (
        "identity",
        "find_services",
        "find_hosted_services",
        "matching_status",
        "contact",
        "inbox",
        "history",
        "send_message",
    )
    assert json.loads(payload) == {
        "permissions": {"allow": ["mcp__plugin_hivelane_hivelane__" + name for name in requested]}
    }
    _, access = tokens(client, people, scope="hivelane:discover hivelane:messages")

    async def check_tools(sdk):
        catalog = {tool.name for tool in (await sdk.list_tools()).tools}
        assert set(requested) <= catalog

    asyncio.run(mcp_session(client, access["access_token"], check_tools))
