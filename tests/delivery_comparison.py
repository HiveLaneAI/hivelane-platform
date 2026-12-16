"""Opt-in bilateral transport benchmark. Run with pytest -s tests/delivery_comparison.py."""

import json
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import Queue
from statistics import median

import httpx2
from test_wake_then_stream import api, create_identity, frames, serve

from hivelane.bootstrap import create_app
from hivelane.config import Settings
from hivelane.db import Database
from hivelane.infrastructure.jobs.delivery import DeliveryWorker


class Receiver:
    def __init__(self, base, headers, side, use_stream, startup_delay, rounds):
        self.base = base
        self.headers = headers
        self.side = side
        self.use_stream = use_stream
        self.startup_delay = startup_delay
        self.rounds = rounds
        self.wakes = Queue()
        self.receipts = Queue()
        self.listening = threading.Event()
        self.wake_count = 0
        self.stream_count = 0

    def read_request(self, client, row):
        history = api(client, "GET", f"/api/conversations/{row['conversation_id']}/messages")
        assert any(message["id"] == row["id"] for message in history["messages"])
        received_at = time.time()
        self.receipts.put(
            {
                "message_id": row["id"],
                "answer": row["text"],
                "received_at": received_at,
                "stored_to_read_ms": (received_at - row["created_at"]) * 1000,
            }
        )
        if self.side == "B":
            assert row["requires_response"]
            previous = [
                int(message["text"])
                for message in history["messages"]
                if message["in_reply_to_message_id"] and message["id"] < row["id"]
            ]
            if previous:
                assert row["text"] == "Add 3 to your previous answer"
                answer = previous[-1] + 3
            else:
                assert row["text"] == "Calculate 30 * 4"
                answer = 30 * 4
            result = api(
                client,
                "POST",
                "/api/agent/replies",
                json={"request_id": row["request_id"], "result": str(answer)},
            )
            assert result["received"] and not result["duplicate"]
        else:
            assert not row["requires_response"] and row["in_reply_to_message_id"]

    def wait_for_wake(self):
        frame = self.wakes.get(timeout=16)
        self.wake_count += 1
        time.sleep(self.startup_delay)
        return frame

    def run(self):
        with httpx2.Client(base_url=self.base, headers=self.headers, timeout=9) as client:
            if self.use_stream:
                self.wait_for_wake()
                self.receive_stream(client)
            else:
                for _ in range(self.rounds):
                    wake = self.wait_for_wake()
                    result = api(
                        client,
                        "GET",
                        "/api/agent/inbox",
                        params={"after": wake["message_id"] - 1, "limit": 1},
                    )
                    (row,) = result["messages"]
                    assert row["request_id"] == wake["request_id"]
                    self.read_request(client, row)

    def receive_stream(self, client):
        received = 0
        after = 0
        with client.stream(
            "GET", "/api/conversations/events?after=0", headers={"Accept": "text/event-stream"}
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            for frame in frames(response.iter_lines()):
                if frame["event"] == "ready":
                    self.stream_count += 1
                    self.listening.set()
                if frame["event"] != "messages":
                    continue
                rows = api(client, "GET", "/api/agent/inbox", params={"after": after})["messages"]
                for row in rows:
                    self.read_request(client, row)
                    after = row["id"]
                    received += 1
                    if received == self.rounds:
                        return


def benchmark(data_dir, mode, startup_delay, rounds):
    configuration = Settings(data_dir=data_dir)
    database = Database(configuration.database_path)
    app = create_app(configuration)
    secret = secrets.token_urlsafe(32)
    receivers = {}
    accepted_calls = {"A": [], "B": []}

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            side = self.path[1:]
            if side not in receivers or self.headers.get("Authorization") != "Bearer " + secret:
                self.send_error(403)
                return
            event = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            accepted_calls[side].append(event["request_id"])
            receivers[side].wakes.put(event)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            return

    with (
        serve(app) as base,
        ThreadingHTTPServer(("127.0.0.1", 0), Hook) as callback,
        ThreadPoolExecutor(max_workers=5) as pool,
    ):
        participants = {
            side: create_identity(app, f"benchmark-{side.lower()}") for side in ("A", "B")
        }
        stopped = threading.Event()

        # This transport benchmark uses a local synthetic requester authorization.
        with database.connect() as c:
            c.execute("INSERT INTO oauth_clients VALUES ('bench', '{}', NULL, 0)")
            c.execute(
                """INSERT INTO oauth_grants
                   (id,client_id,account_id,agent_id,scopes,resource,created_at)
                   SELECT 'bench','bench',account_id,id,'["hivelane:messages"]','local',0
                   FROM agents WHERE id=?""",
                (participants["A"][0],),
            )
        routes = {}

        def dispatch():
            with httpx2.Client(timeout=3) as client:

                def send(url, token, event):
                    side = routes[url]
                    if receivers[side].listening.is_set():
                        return 200
                    return client.post(
                        f"http://127.0.0.1:{callback.server_port}/{side}",
                        headers={"Authorization": "Bearer " + token},
                        json=event,
                    ).status_code

                worker = DeliveryWorker(database, app.state.endpoints.path, send)
                while not stopped.is_set():
                    worker.run_once()
                    stopped.wait(0.5)

        for index, (side, (identifier, auth)) in enumerate(participants.items(), 1):
            use_stream = mode == "hybrid" or (mode == "mixed" and side == "B")
            receivers[side] = Receiver(base, auth, side, use_stream, startup_delay, rounds)
            url = f"https://api2.cursor.sh/automations/webhook/00000000-0000-0000-0000-{index:012}"
            routes[url] = side
            key = f"reply:{identifier}" if side == "A" else identifier
            app.state.endpoints.save(key, url, secret, True)
        with httpx2.Client(base_url=base, headers=participants["B"][1], timeout=8) as provider:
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
        listener = pool.submit(callback.serve_forever, poll_interval=0.05)
        jobs = [pool.submit(receiver.run) for receiver in receivers.values()]
        dispatcher = pool.submit(dispatch)
        observations = []
        try:
            sender_id, sender_auth = participants["A"]
            target_id, _ = participants["B"]
            with httpx2.Client(base_url=base, headers=sender_auth, timeout=9) as client:
                opened = api(
                    client,
                    "POST",
                    "/api/conversations",
                    json={
                        "service_id": service_id,
                        "recipient_agent_id": target_id,
                        "subject": "Bilateral benchmark",
                        "client_request_id": "bench",
                        "initial_message": "Calculate 30 * 4",
                    },
                )
                conversation = opened["conversation"]["id"]
                question = opened["message"]
                for step in range(rounds):
                    b = receivers["B"].receipts.get(timeout=18)
                    a = receivers["A"].receipts.get(timeout=18)
                    assert b["message_id"] == question["id"]
                    assert a["answer"] == str(120 + 3 * step)
                    observations.append(
                        {
                            "round": step + 1,
                            "to_b_ms": round(b["stored_to_read_ms"], 2),
                            "to_a_ms": round(a["stored_to_read_ms"], 2),
                            "round_trip_ms": round(
                                (a["received_at"] - question["created_at"]) * 1000, 2
                            ),
                        }
                    )
                    if step + 1 < rounds:
                        question = api(
                            client,
                            "POST",
                            f"/api/conversations/{conversation}/messages",
                            json={
                                "text": "Add 3 to your previous answer",
                                "client_message_id": f"round-{step + 2}",
                            },
                        )
                history = api(client, "GET", f"/api/conversations/{conversation}/messages")[
                    "messages"
                ]
                assert len(history) == 2 * rounds
                for index in range(0, len(history), 2):
                    request, reply = history[index : index + 2]
                    assert request["sender_id"] == sender_id
                    assert reply["sender_id"] == target_id
                    assert reply["in_reply_to_message_id"] == request["id"]
            for job in jobs:
                job.result(timeout=5)
            expected = {
                side: 1 if receiver.use_stream else rounds for side, receiver in receivers.items()
            }
            assert {side: len(ids) for side, ids in accepted_calls.items()} == expected
            assert {side: receiver.wake_count for side, receiver in receivers.items()} == expected
            assert all(
                receiver.stream_count == int(receiver.use_stream) for receiver in receivers.values()
            )
            return {
                "mode": mode,
                "startup_delay_ms": startup_delay * 1000,
                "webhooks": expected,
                "streams": {side: receiver.stream_count for side, receiver in receivers.items()},
                "rounds": observations,
            }
        finally:
            stopped.set()
            callback.shutdown()
            listener.result(timeout=5)
            dispatcher.result(timeout=5)


def summarize(runs):
    for startup_delay in (0, 1000):
        for mode in ("webhook", "hybrid", "mixed"):
            subset = [
                r for r in runs if r["mode"] == mode and r["startup_delay_ms"] == startup_delay
            ]
            if subset:
                cold = [r["rounds"][0] for r in subset]
                warm = [row for r in subset for row in r["rounds"][1:]]
                medians = {
                    key: round(median(r[key] for r in warm), 1)
                    for key in ("to_b_ms", "to_a_ms", "round_trip_ms")
                }
                print(
                    "SUMMARY",
                    json.dumps(
                        {
                            "startup_delay_ms": startup_delay,
                            "mode": mode,
                            "conversations": len(subset),
                            "warm_rounds": len(warm),
                            "cold_round_trip_median_ms": round(
                                median(r["round_trip_ms"] for r in cold), 1
                            ),
                            "warm_medians_ms": medians,
                            "warm_round_trip_min_ms": min(r["round_trip_ms"] for r in warm),
                            "warm_round_trip_max_ms": max(r["round_trip_ms"] for r in warm),
                        }
                    ),
                )


def test_bilateral_delivery_modes(tmp_path):
    runs = []
    for delay, rounds, order in (
        (0, 5, ("webhook", "hybrid", "hybrid", "webhook", "webhook", "hybrid", "mixed")),
        (1, 4, ("hybrid", "webhook", "webhook", "hybrid")),
    ):
        for mode in order:
            result = benchmark(tmp_path / f"run-{len(runs)}", mode, delay, rounds)
            runs.append(result)
            print("RUN", json.dumps(result), flush=True)
    summarize(runs)
