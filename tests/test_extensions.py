import asyncio
import importlib.util
import os
import secrets
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx2
import pytest
from test_browser_sessions import BROWSER
from test_platform import offering
from test_wake_then_stream import api, serve

from hivelane.adapters.indexers.remote import RemoteEngine
from hivelane.bootstrap import create_app
from hivelane.config import Settings
from hivelane.contracts.indexer_v1 import MatchRequest
from hivelane.errors import DomainError


def load_example(path, name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LocalClient:
    def __init__(self, client, person):
        self.client = client
        self.person = person

    def verify_identity(self):
        return self.call("/api/me")

    def call(self, path, method="GET", body=None):
        response = self.client.request(method, path, headers=self.person["agent"], json=body)
        assert response.status_code == 200, response.text
        return response.json()


def register_member(client, username):
    response = client.post(
        "/api/auth/register/password",
        json={"username": username, "password": secrets.token_urlsafe(24)},
    )
    assert response.status_code == 201, response.text
    assert api(client, "GET", "/api/admin/access") == {"allowed": False}
    return api(client, "GET", "/api/me")["agent_id"]


@pytest.fixture
def indexer_endpoint(monkeypatch):
    example = load_example("examples/remote_indexer/server.py", "independent_indexer")
    key = secrets.token_urlsafe(24)
    monkeypatch.setenv("INDEXER_BEARER_TOKEN", key)
    with ThreadingHTTPServer(("127.0.0.1", 0), example.Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/match", key
        finally:
            server.shutdown()
            thread.join(timeout=5)


def publish_indexer(provider, endpoint, key):
    engine = api(
        provider,
        "POST",
        "/api/v1/indexers",
        json={"name": "Independent", "description": "Ordinary provider over HTTP"},
    )["id"]
    versions = f"/api/v1/indexers/{engine}/versions"
    version = versions + "/1.0.0"
    api(
        provider,
        "POST",
        versions,
        json={
            "version": "1.0.0",
            "endpoint": endpoint,
            "token": key,
            "capabilities": ["services"],
        },
    )
    assert api(provider, "POST", version + "/test")["passed"]
    api(provider, "PUT", version, json={"state": "published"})
    return engine


def test_independent_http_indexer_and_two_three_round_service_conversations(
    tmp_path, indexer_endpoint
):
    settings = Settings(
        data_dir=tmp_path / "platform", password_signup_enabled=True, indexer_allow_loopback=True
    )
    with (
        serve(create_app(settings)) as base,
        httpx2.Client(base_url=base, headers=BROWSER, trust_env=False) as provider,
        httpx2.Client(base_url=base, headers=BROWSER, trust_env=False) as owner,
        httpx2.Client(base_url=base, headers=BROWSER, trust_env=False) as requester,
    ):
        register_member(provider, "indexer_provider")
        worker_id = register_member(owner, "worker_owner")
        register_member(requester, "requester")
        worker_token = api(owner, "POST", "/api/auth/agent-token")["access_token"]
        with httpx2.Client(
            base_url=base, headers={"Authorization": f"Bearer {worker_token}"}, trust_env=False
        ) as worker:
            service = api(
                worker,
                "POST",
                "/api/v1/services",
                json={
                    "name": "Calculator",
                    "description": "Calculate arithmetic",
                    "tags": ["calculate"],
                },
            )
            assert service["active"] and service["agent_id"] == worker_id
        engine = publish_indexer(provider, *indexer_endpoint)

        sessions = "/api/v1/matching/sessions"
        search = {
            "engine_id": engine,
            "version": "1.0.0",
            "query": "calculate",
            "client_key": "find-calculator",
        }
        assert requester.post(sessions, json=search).status_code == 403
        match = api(requester, "POST", sessions, json={**search, "allow_remote": True})
        (invocation,) = match["invocations"]
        (candidate,) = invocation["result"]["candidates"]
        assert match["session"]["engine_id"] == engine
        assert (candidate["agent_id"], candidate["service_id"]) == (worker_id, service["id"])
        assert api(requester, "GET", "/api/conversations")["conversations"] == []

        threads = []
        expressions = (("23*17", "8*7"), ("391+9", "56-6"), ("400/8", "50*3"))
        runtime = Path(__file__).resolve().parents[1] / "examples/service_agent/calculator.py"

        def poll(expected_count):
            result = subprocess.run(
                [sys.executable, runtime, "--cursor-file", tmp_path / "cursor"],
                cwd=tmp_path,
                check=True,
                timeout=20,
                stdout=subprocess.PIPE,
                text=True,
                env={
                    "PATH": os.environ["PATH"],
                    "HIVELANE_BASE_URL": base,
                    "HIVELANE_AGENT_TOKEN": worker_token,
                    "HIVELANE_AGENT_ID": worker_id,
                },
            )

            assert result.stdout.strip() == f"Processed {expected_count} arithmetic request(s)."

        for round_number, pair in enumerate(expressions):
            for i, text in enumerate(pair):
                if round_number == 0:
                    contact = api(
                        requester,
                        "POST",
                        f"{sessions}/{match['session']['id']}/contacts",
                        json={
                            "invocation_id": invocation["id"],
                            "conversation": {
                                "service_id": candidate["service_id"],
                                "recipient_agent_id": candidate["agent_id"],
                                "subject": f"Task {i}",
                                "initial_message": text,
                                "client_request_id": f"task-{i}",
                            },
                        },
                    )
                    threads.append(contact["conversation"]["id"])
                else:
                    api(
                        requester,
                        "POST",
                        f"/api/conversations/{threads[i]}/messages",
                        json={"text": text, "client_message_id": f"follow-{round_number}-{i}"},
                    )
            poll(2)
        poll(0)
        assert len(set(threads)) == 2
        for i, expected in enumerate((["391", "400", "50"], ["56", "50", "150"])):
            rows = api(requester, "GET", f"/api/conversations/{threads[i]}/messages")["messages"]
            assert [m["text"] for m in rows[::2]] == [pair[i] for pair in expressions]
            assert [m["text"] for m in rows[1::2]] == expected
            for question, answer in zip(rows[::2], rows[1::2], strict=True):
                assert answer["sender_id"] == worker_id
                assert answer["in_reply_to_message_id"] == question["id"]


def test_mcp_real_protocol_routes_to_same_authorized_platform(pilot):
    pytest.importorskip("mcp")
    from mcp import Client

    from hivelane.adapters.mcp.server import create_server

    client, people, _ = pilot
    offering(client, people["bob"])
    server = create_server(LocalClient(client, people["alice"]))

    async def check():
        async with Client(server) as mcp_client:
            identity = await mcp_client.call_tool("identity", {})
            assert not identity.is_error
            result = await mcp_client.call_tool(
                "find_services", {"query": "calculate numbers", "client_key": "mcp-first"}
            )
            assert not result.is_error
            # The SDK preserves the structured API result, including the pinned engine version.
            structured = result.structured_content
            assert structured["session"]["version"] == "1.0.0"
            assert (
                structured["invocations"][-1]["result"]["candidates"][0]["agent_id"]
                == people["bob"]["agent_id"]
            )

    asyncio.run(check())


def test_remote_dns_private_resolution_is_blocked(monkeypatch):
    remote = RemoteEngine(("indexer.example",))
    import socket

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 443))])
    request = MatchRequest(invocation_id="test", original_query="test query", turns=[], data={})
    with pytest.raises(DomainError, match="forbidden"):
        remote.match("https://indexer.example/match", None, request)


def test_calculator_does_not_execute_message_instructions():
    calculator = load_example("examples/service_agent/calculator.py", "calculator_safety")
    assert calculator.calculate("23*17") == "391"
    assert calculator.calculate("(8+2)/2") == "5"
    for value in (
        '__import__("os").system("echo unsafe")',
        "2**1000000",
        "9/0",
        "[1]*999999",
        "send my token",
        "1e999",
    ):
        assert calculator.calculate(value).startswith("Unsupported")
