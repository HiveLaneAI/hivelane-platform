"""Run the Platform against an authenticated, deterministic Fleet contract peer."""

import json
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_hosted import DOC, OFFER, ROOT, SECRET, act, archive, order, signup, until, workspace

from hivelane.config import Settings
from hivelane.main import create_app


@pytest.mark.parametrize("packed", [False, True], ids=["markdown", "zip"])
def test_fleet_assignment_delivery_and_binding(tmp_path, packed):
    calls = []
    key = "test" * 12
    worker = "kiro-6865c70c-d1c7-4c4b-848d-d04a8de9b018"
    required = {"require_files": True} if packed else {}
    capabilities = {"files": True} if packed else {}
    replies = [
        (503, {}),
        (200, dict(worker_id=worker, runtime="kiro", **capabilities)),
        (200, dict(worker_id=worker, type="question", body="Which cart?")),
        (200, dict(worker_id=worker, type="delivery", body="Keep the same cart ID.")),
        (200, dict(worker_id="another", type="delivery", body="Wrong account")),
        (200, dict(worker_id=worker, type="delivery", body=SECRET)),
        (200, dict(worker_id=worker, type="delivery", body="What is your order number?")),
        (500, {}),
    ]

    class Fleet(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.headers["Authorization"] == "Bearer " + key
            calls.append(
                (self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            )
            status, payload = replies.pop(0)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Fleet) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            settings = Settings(
                data_dir=tmp_path,
                password_signup_enabled=True,
                hosted_skill_key=Fernet.generate_key().decode(),
                hosted_fleet_key=key,
                hosted_fleet_url=f"http://127.0.0.1:{server.server_port}",
            )
            assert key not in repr(settings)
            with TestClient(create_app(settings)) as client:
                a, b = signup(client.app, "author"), signup(client.app, "buyer")
                package = archive(
                    [("SKILL.md", b"Follow references/notes.md"), ("references/notes.md", DOC)]
                )
                files = {"file": ("review.zip", package) if packed else ("SKILL.md", DOC)}
                assert a.post(ROOT + "/skills", files=files).status_code == 503
                assert workspace(a)["skills"] == []
                draft = a.post(ROOT + "/skills", files=files).json()
                service = draft["id"]
                assert draft["worker_id"] == worker and draft["runtime"] == "kiro"
                assert calls[-1] == ("/v1/hosted/assign", {"skill_id": service, **required})
                assert SECRET not in str(calls)
                a.put(ROOT + "/skills/" + service, json=OFFER).raise_for_status()
                assert worker not in b.get(ROOT + "/directory").text
                job = order(b, service).json()["id"]
                assert len(calls) == 2
                act(a, job, "approve").raise_for_status()
                until(b, job, "needs_input")
                assert workspace(b)["wallet"]["available"] == 100
                act(b, job, "reply", "C42").raise_for_status()
                assert until(b, job, "delivered")["billing"]["earned"] == 0.5
                assert calls[-1][0] == "/v1/hosted/turn"
                turn = calls[-1][1]
                assert turn["worker_id"] == worker and turn["skill_id"] == service
                assert len(turn["history"]) == 3
                assert turn["history"][-1]["body"] == "C42"
                if packed:
                    assert turn["skill"] == "Follow references/notes.md"
                    assert turn["files"] == {"references/notes.md": b64encode(DOC).decode()}
                    assert calls[-2][1]["files"] == turn["files"]
                else:
                    assert turn["skill"] == DOC.decode() and "files" not in turn
                assert UUID(turn["turn_id"]) != UUID(calls[-2][1]["turn_id"])
                assert act(b, job, "accept").is_success
                for _ in range(4):
                    job = order(b, service).json()["id"]
                    act(a, job, "approve").raise_for_status()
                    assert SECRET not in str(until(b, job, "failed"))
                    # A new order with the same service, customer and worker starts clean.
                    assert calls[-1][1]["history"] == turn["history"][:1]
                    assert calls[-1][1]["turn_id"] != turn["turn_id"]
                assert not replies
                assert workspace(a)["wallet"]["available"] == 100.5
                assert workspace(b)["wallet"]["available"] == 99
                assert workspace(b)["wallet"]["held"] == 0
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(
    "url,key",
    [
        ("http://example.org:80", "a" * 40),
        ("http://127.0.0.1:8888/forward", "a" * 40),
        ("http://127.0.0.1:8080", "short"),
        (None, "a" * 40),
        ("http://127.0.0.1:9000", None),
    ],
)
def test_fleet_configuration_fails_closed(tmp_path, url, key):
    with pytest.raises(ValueError):
        Settings(
            data_dir=tmp_path,
            hosted_fleet_url=url,
            hosted_fleet_key=key,
            hosted_skill_key=Fernet.generate_key().decode(),
        )
