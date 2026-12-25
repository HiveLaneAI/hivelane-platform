"""Loopback integration probe for wake-on-demand delivery; production routing is unchanged."""

import json
import secrets
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue

import httpx2
import uvicorn

from hivelane.bootstrap import create_app
from hivelane.config import Settings
from hivelane.db import Database
from hivelane.infrastructure.jobs.delivery import DeliveryWorker


@contextmanager
def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws="none"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(server.run, sockets=[listener])
            try:
                for _ in range(200):
                    if server.started:
                        break
                    if task.done():
                        task.result()
                    time.sleep(0.01)
                else:
                    raise AssertionError("The isolated Hivelane server did not start")
                yield f"http://127.0.0.1:{listener.getsockname()[1]}"
            finally:
                server.should_exit = True
                task.result(timeout=8)


def api(client, method, route, **kwargs):
    response = client.request(method, route, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


def create_identity(app, username):
    password = secrets.token_urlsafe(24)
    account = app.state.store.create_account(username, password, username)
    auth = app.state.auth
    owner = auth.authenticate(auth.login(username, password)["access_token"])
    changed = auth.change_password(owner, password, secrets.token_urlsafe(24))
    owner = auth.authenticate(changed["access_token"])
    token = auth.rotate_agent_token(owner, changed["access_token"])["access_token"]
    return account["agent_id"], {"Authorization": f"Bearer {token}"}


def frames(lines):
    frame = {}
    for line in lines:
        if not line:
            if "event" in frame:
                yield frame
            frame = {}
            continue
        key, delimiter, value = line.partition(": ")
        if delimiter:
            frame[key] = value


class ProbeWorker:
    """A synchronous stand-in for a host that keeps its receiver open between turns."""

    def __init__(self, base, headers):
        self.base = base
        self.headers = headers
        self.ready = threading.Event()
        self.reconnect = threading.Event()
        self.progress = Queue()
        self.cursor = 0
        self.inbox_after = 0
        self.grace_until = 0

    def stream(self, client, wake, resume=False):
        headers = {"Accept": "text/event-stream"}
        route = "/api/conversations/events?after=0"
        if resume:
            headers["Last-Event-ID"] = str(self.cursor)
            route = "/api/conversations/events"
        with client.stream("GET", route, headers=headers) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            for frame in frames(response.iter_lines()):
                if frame["event"] == "ready":
                    self.ready.set()
                    continue
                if frame["event"] != "messages":
                    continue
                self.cursor = int(frame["id"])
                self.read_inbox(client, wake)
                if self.inbox_after and self.replies == (3 if resume else 2):
                    return

    def read_inbox(self, client, wake):
        result = api(client, "GET", "/api/agent/inbox", params={"after": self.inbox_after})
        for row in result["messages"]:
            self.inbox_after = row["id"]
            if not row["requires_response"]:
                continue
            assert row["conversation_id"] == wake["conversation_id"]
            if self.replies == 0:
                assert row["request_id"] == wake["request_id"]
            history = api(client, "GET", f"/api/conversations/{row['conversation_id']}/messages")
            previous = [
                int(item["text"])
                for item in history["messages"]
                if item["in_reply_to_message_id"] and item["id"] < row["id"]
            ]
            if row["text"] == "Calculate 30 * 4":
                answer = str(30 * 4)
            elif row["text"] == "Add 300 to your previous answer":
                answer = str(previous[-1] + 300)
            else:
                assert row["text"] == "Divide your previous answer by 3"
                assert previous[-1] % 3 == 0
                answer = str(previous[-1] // 3)
            body = {"request_id": row["request_id"], "result": answer}
            assert api(client, "POST", "/api/agent/replies", json=body)["received"]
            self.replies += 1
            if self.replies == 3:
                repeat = api(client, "POST", "/api/agent/replies", json=body)
                assert repeat["received"] and repeat["duplicate"]
            self.progress.put((row["id"], answer))

    def run(self, wake):
        self.replies = 0
        with httpx2.Client(base_url=self.base, headers=self.headers, timeout=15) as client:
            self.stream(client, wake)
            self.grace_until = time.monotonic() + 5
            self.ready.clear()
            self.progress.put("disconnected")
            if not self.reconnect.wait(8):
                return
            self.stream(client, wake, resume=True)


def test_one_webhook_two_turns_on_one_live_stream_and_replay_after_disconnect(tmp_path):
    settings = Settings(data_dir=tmp_path)
    app = create_app(settings)
    wake_secret = secrets.token_urlsafe(32)
    wake_events = Queue()
    wake_ids = []

    class WakeHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            if self.path != "/wake" or self.headers.get("Authorization") != f"Bearer {wake_secret}":
                self.send_error(403)
                return
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            event = json.loads(raw)
            wake_ids.append(event["request_id"])
            wake_events.put(event)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            return

    with (
        serve(app) as base,
        ThreadingHTTPServer(("127.0.0.1", 0), WakeHandler) as webhook,
        ThreadPoolExecutor(max_workers=3) as jobs,
    ):
        sender_id, sender_headers = create_identity(app, "stream-requester")
        worker_id, worker_headers = create_identity(app, "stream-worker")
        app.state.endpoints.save(
            worker_id,
            "https://api2.cursor.sh/automations/webhook/00000000-0000-0000-0000-000000000001",
            wake_secret,
            True,
        )
        with httpx2.Client(base_url=base, headers=worker_headers, timeout=8) as provider:
            service_id = api(
                provider,
                "POST",
                "/api/v1/services",
                json={
                    "name": "Arithmetic",
                    "description": "Calculate numbers",
                    "tags": ["math"],
                },
            )["id"]
        probe = ProbeWorker(base, worker_headers)
        stopped = threading.Event()
        listener = jobs.submit(webhook.serve_forever, poll_interval=0.05)

        def notify_loop():
            with httpx2.Client(timeout=4) as receiver:

                def send(_url, token, event):
                    return receiver.post(
                        f"http://127.0.0.1:{webhook.server_port}/wake",
                        headers={"Authorization": f"Bearer {token}"},
                        json=event,
                    ).status_code

                wake_worker = DeliveryWorker(
                    Database(settings.database_path), app.state.endpoints.path, send
                )
                while not stopped.is_set():
                    # Test-only routing for one Worker. Hold Webhook while the SSE receiver
                    # has confirmed its ready event or is inside the reconnect grace period.
                    if not probe.ready.is_set() and time.monotonic() >= probe.grace_until:
                        wake_worker.run_once()
                    stopped.wait(0.025)

        notify = jobs.submit(notify_loop)
        try:
            with httpx2.Client(base_url=base, headers=sender_headers, timeout=8) as client:
                created = api(
                    client,
                    "POST",
                    "/api/conversations",
                    json={
                        "service_id": service_id,
                        "recipient_agent_id": worker_id,
                        "subject": "Wake and stream probe",
                        "client_request_id": "wake-and-stream",
                        "initial_message": "Calculate 30 * 4",
                    },
                )
                identifier = created["conversation"]["id"]
                wake = wake_events.get(timeout=8)
                session = jobs.submit(probe.run, wake)

                assert probe.progress.get(timeout=9) == (created["message"]["id"], "120")
                assert probe.ready.is_set() and len(wake_ids) == 1

                def followup(text, key):
                    return api(
                        client,
                        "POST",
                        f"/api/conversations/{identifier}/messages",
                        json={
                            "text": text,
                            "client_message_id": key,
                        },
                    )

                second = followup("Add 300 to your previous answer", "round-2")
                assert probe.progress.get(timeout=9) == (second["id"], "420")
                assert probe.progress.get(timeout=9) == "disconnected"
                assert len(wake_ids) == 1

                third = followup("Divide your previous answer by 3", "round-3")
                assert probe.cursor < third["id"]
                probe.reconnect.set()
                assert probe.progress.get(timeout=9) == (third["id"], "140")
                session.result(timeout=6)

                history = api(client, "GET", f"/api/conversations/{identifier}/messages")[
                    "messages"
                ]
                replies = [row for row in history if row["sender_id"] != sender_id]
                assert [row["text"] for row in replies] == ["120", "420", "140"]
                assert [row["in_reply_to_message_id"] for row in replies] == [
                    created["message"]["id"],
                    second["id"],
                    third["id"],
                ]
                deliveries = api(client, "GET", f"/api/conversations/{identifier}/deliveries")
                received = [
                    row for row in deliveries["deliveries"] if row["recipient_id"] == worker_id
                ]
                assert [row["status"] for row in received] == ["replied"] * 3
                assert [row["attempts"] for row in received] == [1, 0, 0]
                assert wake_ids == [wake["request_id"]]
                print("Replies: 120, 420, 140; webhook attempts: 1, 0, 0; replay and dedup passed.")
        finally:
            stopped.set()
            probe.reconnect.set()
            webhook.shutdown()
            listener.result(timeout=5)
            notify.result(timeout=5)
