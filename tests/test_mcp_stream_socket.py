"""Local wire check with actual Uvicorn, HTTP/1.1 chunking and two SSE clients."""

import json
import socket
import time
from contextlib import contextmanager
from http.client import HTTPConnection

import uvicorn
from test_mcp_http import hosted as hosted
from test_mcp_stream import (
    EVENT,
    EXTENSION,
    JOB,
    SUB,
    VERSION,
    auth,
    publish,
    request,
    tool,
    worker_auth,
)
from test_mcp_stream import push as push


@contextmanager
def subscribe(address, token, name, arguments):
    client = HTTPConnection(*address, timeout=12)
    params = {
        "name": name,
        "arguments": arguments,
        "cursor": None,
        "heartbeatMs": 5000,
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": VERSION,
            "io.modelcontextprotocol/clientInfo": {"name": "wire-check", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {"extensions": {EXTENSION: {}}},
        },
    }
    body = json.dumps(dict(jsonrpc="2.0", id=7, method="events/stream", params=params))
    headers = {
        "Host": "hivelane.test",
        "MCP-Protocol-Version": VERSION,
        "Mcp-Method": "events/stream",
        "Mcp-Name": name,
        "Authorization": "Bearer " + token,
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    try:
        client.request("POST", "/mcp", body, headers)
        with client.getresponse() as response:
            assert response.status == 200, response.status
            assert response.getheader("content-type").startswith("text/event-stream")

            def read(kind="event"):
                deadline = time.monotonic() + 15
                for line in response:
                    assert time.monotonic() < deadline, "Only keepalives arrived"
                    if line.startswith(b"data:"):
                        frame = json.loads(line[5:])
                        assert frame["params"]["_meta"][SUB] == 7
                        if frame["method"].endswith("/heartbeat"):
                            continue
                        assert frame["method"] == "notifications/events/" + kind, frame.get(
                            "method"
                        )
                        return frame["params"]
                raise AssertionError("premature close")

            assert read("active")["heartbeatMs"] == 5000
            yield read
    finally:
        client.close()


def test_real_socket(push):
    client, people, db, settings = push
    worker = worker_auth(push)
    buyer = auth(push)
    agent = people["bob"]["agent_id"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(16)
        address = sock.getsockname()
        server = uvicorn.Server(
            uvicorn.Config(
                client.app,
                lifespan="off",
                access_log=False,
                log_config=None,
                timeout_graceful_shutdown=3,
            )
        )
        thread = client.portal.start_task_soon(server.serve, [sock])
        try:
            with subscribe(address, worker, JOB, dict(agent_id=agent)) as jobs:
                check = jobs()["data"]
                tool(
                    push,
                    worker,
                    "reply",
                    request_id=check["request_id"],
                    result="Connection received.",
                )
                assert tool(push, worker, "worker_request_status")["communication_ready"]
                publish(push, worker)
                cid = request(push, buyer)
                with subscribe(address, buyer, EVENT, dict(conversation_id=cid)) as replies:
                    for i, result in enumerate(("3", "32", "64")):
                        if i:
                            tool(
                                push,
                                buyer,
                                "send_message",
                                conversation_id=cid,
                                text=("", "Add 29", "Double it")[i],
                                client_message_id=f"socket-{i}",
                            )
                        item = jobs()
                        assert item["name"] == JOB and item["data"]["conversation_id"] == cid
                        tool(
                            push,
                            worker,
                            "reply",
                            request_id=item["data"]["request_id"],
                            result=result,
                        )
                        reply = replies()
                        assert reply["name"] == EVENT and reply["data"]["conversation_id"] == cid
                        last = tool(push, buyer, "history", conversation_id=cid)["messages"][-1]
                        assert (
                            last["text"] == result
                            and last["in_reply_to_message_id"] == item["data"]["message_id"]
                        )
        finally:
            server.should_exit = True
            thread.result(10)
        assert not tool(push, worker, "worker_request_status")["communication_ready"]
