from concurrent.futures import ThreadPoolExecutor

from conftest import CHANGED_PASSWORD
from test_endpoints import KEY_A, KEY_B, URL_A

from hivelane.delivery import DeliveryWorker
from hivelane.modules.messaging.repository import CONNECTION_CHECK_AGENT_ID

PATH = "/api/bot/webhook/check"


def test_worker_checks_its_own_connection_through_the_actual_message_path(pilot):
    client, people, database = pilot
    alice, bob = people["alice"], people["bob"]
    workflow = client.app.state.worker_check
    assert client.get(PATH, headers=alice["owner"]).json()["state"] == "delivery_disabled"
    workflow.delivery_enabled = True
    assert client.post(PATH, headers=alice["agent"]).status_code == 403
    assert client.post(PATH, headers=alice["owner"]).json()["state"] == "configure"
    assert (
        client.put(
            "/api/bot/webhook", headers=alice["owner"], json={"url": URL_A, "token": KEY_A}
        ).status_code
        == 200
    )
    assert client.get(PATH, headers=alice["owner"]).json() == {"state": "ready"}

    with ThreadPoolExecutor(max_workers=2) as pool:
        starts = list(
            pool.map(lambda _: client.post(PATH, headers=alice["owner"]).json(), range(2))
        )
    assert starts == [{"state": "pending"}] * 2
    queued = client.get("/api/agent/inbox", headers=alice["agent"]).json()["messages"][0]
    premature = client.post(
        "/api/agent/replies",
        headers=alice["agent"],
        json={"request_id": queued["request_id"], "result": "Premature reply"},
    )
    assert premature.status_code == 409

    events = []
    worker = DeliveryWorker(
        database,
        workflow.endpoints.path,
        sender=lambda url, secret, event: events.append(event) or 200,
    )
    assert worker.run_once() and not worker.run_once()
    (event,) = events
    assert client.get(PATH, headers=alice["owner"]).json() == {"state": "accepted"}
    assert client.get(PATH, headers=bob["owner"]).json()["state"] == "configure"
    request = client.get(
        "/api/agent/inbox",
        headers=alice["agent"],
        params={"after": event["message_id"] - 1, "limit": 1},
    ).json()["messages"][0]
    assert request["sender_id"] == CONNECTION_CHECK_AGENT_ID
    assert request["request_id"] == event["request_id"]
    history = f"/api/conversations/{event['conversation_id']}/messages"
    assert client.get(history, headers=alice["agent"]).json()["messages"][0]["id"] == request["id"]
    assert client.get(history, headers=bob["agent"]).status_code == 404

    reply = {"request_id": event["request_id"], "result": "Connection received."}
    assert client.post("/api/agent/replies", headers=bob["agent"], json=reply).status_code == 404
    assert client.post("/api/agent/replies", headers=alice["agent"], json=reply).json()["received"]
    result = client.get(PATH, headers=alice["owner"]).json()
    assert result["state"] == "verified" and result["reply"] == reply["result"]
    assert client.get("/api/conversations", headers=alice["owner"]).json()["conversations"] == []
    assert client.app.state.messaging.updates(alice["agent_id"], 0) == []
    assert client.app.state.messaging.latest_message_id(alice["agent_id"]) == 0
    directory = client.get("/api/agents", headers=alice["owner"]).json()["agents"]
    assert CONNECTION_CHECK_AGENT_ID not in {agent["id"] for agent in directory}

    client.base_url = "https://testserver"
    browser = {"X-Hivelane-Client": "browser"}
    assert (
        client.post(
            "/api/auth/login",
            headers=browser,
            json={"username": "alice", "password": CHANGED_PASSWORD},
        ).status_code
        == 200
    )
    service = client.post(
        "/api/v1/services",
        headers=browser,
        json={"name": "Test service", "description": "Verified in the browser", "active": True},
    )
    assert service.status_code == 200 and service.json()["active"]

    assert (
        client.put(
            "/api/bot/webhook", headers=alice["owner"], json={"url": URL_A, "token": KEY_B}
        ).status_code
        == 200
    )
    assert client.get(PATH, headers=alice["owner"]).json() == {"state": "ready"}


def test_worker_surfaces_delivery_error_and_can_retry(pilot):
    client, people, database = pilot
    owner = people["alice"]["owner"]
    workflow = client.app.state.worker_check
    workflow.delivery_enabled = True
    client.put("/api/bot/webhook", headers=owner, json={"url": URL_A, "token": KEY_A})
    assert client.post(PATH, headers=owner).json() == {"state": "pending"}
    worker = DeliveryWorker(database, workflow.endpoints.path, sender=lambda *args: 401)
    assert worker.run_once()
    assert client.get(PATH, headers=owner).json() == {"state": "failed", "http_status": 401}
    with database.connect() as connection:
        connection.execute("UPDATE conversations SET created_at=0")
    assert client.post(PATH, headers=owner).json() == {"state": "pending"}
    worker.sender = lambda *args: 200
    assert worker.run_once()
    with database.connect() as connection:
        connection.execute("UPDATE conversations SET created_at=0")
    assert client.get(PATH, headers=owner).json() == {"state": "timed_out", "accepted": True}


def test_callback_during_webhook_waits_for_delivery_receipt(pilot):
    client, people, database = pilot
    owner = people["alice"]["owner"]
    workflow = client.app.state.worker_check
    workflow.delivery_enabled = True
    client.put("/api/bot/webhook", headers=owner, json={"url": URL_A, "token": KEY_A})
    assert client.post(PATH, headers=owner).json() == {"state": "pending"}

    def respond_before_receipt(url, token, event):
        response = client.post(
            "/api/agent/replies",
            headers=people["alice"]["agent"],
            json={"request_id": event["request_id"], "result": "Connection received."},
        )
        assert response.json()["received"]
        assert client.get(PATH, headers=owner).json()["state"] == "pending"
        return 200

    worker = DeliveryWorker(database, workflow.endpoints.path, sender=respond_before_receipt)
    assert worker.run_once()
    assert client.get(PATH, headers=owner).json()["state"] == "verified"


def test_external_worker_requires_real_webhook_acceptance_and_its_own_linked_reply(pilot):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    client, people, database = pilot
    owner = people["alice"]["owner"]
    workflow = client.app.state.worker_check
    workflow.delivery_enabled = True
    received = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/webhook" and self.headers["Authorization"] == "Bearer " + KEY_A
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        server.timeout = 3
        url = f"http://127.0.0.1:{server.server_port}/webhook"
        body = {"url": url, "token": KEY_A}
        assert client.put("/api/bot/webhook", headers=owner, json=body).status_code == 422
        workflow.endpoints.approved_urls = (url,)
        assert client.put("/api/bot/webhook", headers=owner, json=body).is_success
        assert client.post(PATH, headers=owner).json()["state"] == "pending"
        thread = threading.Thread(target=server.handle_request)
        thread.start()
        try:
            assert DeliveryWorker(
                database, workflow.endpoints.path, approved_urls=(url,)
            ).run_once()
        finally:
            thread.join()
    assert client.get(PATH, headers=owner).json()["state"] == "accepted"
    (event,) = received
    assert event["type"] == "message.created" and event["requires_response"]
    answer = {"request_id": event["request_id"], "result": "Connection received."}
    assert (
        client.post("/api/agent/replies", headers=people["bob"]["agent"], json=answer).status_code
        == 404
    )
    reply = client.post("/api/agent/replies", headers=people["alice"]["agent"], json=answer).json()
    assert reply["message"]["in_reply_to_message_id"] == event["message_id"]
    assert client.get(PATH, headers=owner).json()["state"] == "verified"
