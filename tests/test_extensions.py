import asyncio
import importlib.util
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import start_conversation
from test_platform import offering, publish, start

from hivelane.adapters.indexers.remote import RemoteEngine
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


def test_independent_http_indexer_and_two_three_round_service_conversations(pilot):
    client, people, db = pilot
    standalone = load_example("examples/remote_indexer/server.py", "independent_indexer")
    calculator = load_example("examples/service_agent/calculator.py", "service_calculator")
    server = ThreadingHTTPServer(("127.0.0.1", 0), standalone.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client.app.state.indexers.remote.allow_loopback = True
        b = people["bob"]
        a = people["alice"]
        offering(client, b)
        identifier = client.post(
            "/api/v1/indexers",
            headers=b["owner"],
            json={"name": "Independent", "description": "Runs outside platform internals"},
        ).json()["id"]
        response = client.post(
            f"/api/v1/indexers/{identifier}/versions",
            headers=b["owner"],
            json={
                "version": "1.0.0",
                "endpoint": f"http://127.0.0.1:{server.server_port}/match",
                "capabilities": ["services"],
            },
        )
        assert response.status_code == 200, response.text
        publish(client, b, identifier)
        match = start(client, a, engine_id=identifier, allow_remote=True)
        assert match["invocations"][-1]["result"]["candidates"][0]["agent_id"] == b["agent_id"]
        conversations = [
            start_conversation(client, people, "first", "23*17"),
            start_conversation(client, people, "second", "8*7"),
        ]
        bot = LocalClient(client, b)
        cursor, count = calculator.run_once(bot)
        assert count == 2
        for round_number, expressions in enumerate([("391+9", "56-6"), ("400/8", "50*3")]):
            for index, text in enumerate(expressions):
                assert (
                    client.post(
                        f"/api/conversations/{conversations[index]}/messages",
                        headers=a["agent"],
                        json={"text": text, "client_message_id": f"follow:{index}:{round_number}"},
                    ).status_code
                    == 200
                )
            cursor, count = calculator.run_once(bot, cursor)
            assert count == 2
        for conversation, expected in zip(
            conversations, [["391", "400", "50"], ["56", "50", "150"]], strict=True
        ):
            rows = client.get(
                f"/api/conversations/{conversation}/messages", headers=a["agent"]
            ).json()["messages"]
            assert len(rows) == 6
            assert [m["text"] for m in rows if m["sender_id"] == b["agent_id"]] == expected
        with db.connect() as c:
            assert c.execute("SELECT count(*) FROM messages").fetchone()[0] == 12
        assert calculator.run_once(bot, cursor)[1] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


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
