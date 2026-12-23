"""Real account sessions, SQLite, multipart and the local inference HTTP boundary."""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from threading import Thread
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.main import create_app

ROOT = "/api/v1/hosted"
SECRET = "Private marker 561934290500 must stay inside the hosted worker."
DOC = ("# Reviewer\nAsk for missing keys before suggesting one fix.\n" + SECRET).encode()
OFFER = dict(
    title="Checkout review",
    offer="One fix",
    needs="A diagram",
    price=1,
    status="published",
    consent=True,
    audience="everyone",
)


def signup(app, name):
    user = TestClient(
        app, base_url="https://hivelane.test", headers={"X-Hivelane-Client": "browser"}
    )
    result = user.post(
        "/api/auth/register/password", json=dict(username=name, password="synthetic-passphrase")
    )
    assert result.status_code == 201, result.text
    user.headers["X-Hivelane-Account"] = user.get("/api/me").json()["account_id"]
    assert user.get("/api/agents").json() == {"agents": []}
    return user


@pytest.fixture
def market(tmp_path):
    replies, requests = [], []

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            requests.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            content = replies.pop(0) if replies else "invalid"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            app = create_app(
                Settings(
                    data_dir=tmp_path,
                    password_signup_enabled=True,
                    hosted_skill_key=Fernet.generate_key().decode(),
                    hosted_model="fixture",
                    hosted_model_port=http.server_port,
                )
            )
            with TestClient(app):
                a, b = signup(app, "author"), signup(app, "client")
                yield a, b, requests, replies
        finally:
            http.shutdown()
            thread.join()


def workspace(client):
    return client.get(ROOT + "/workspace").json()


def archive(entries, compression=ZIP_DEFLATED):
    content = BytesIO()
    with ZipFile(content, "w", compression=compression) as package:
        for name, data in entries:
            package.writestr(name, data)
    return content.getvalue()


def publish(client, price=1, *, file=("SKILL.md", DOC, "text/markdown")):
    upload = client.post(ROOT + "/skills", files={"file": file})
    assert upload.status_code == 201, upload.text
    path = ROOT + "/skills/" + upload.json()["id"]
    assert upload.json()["status"] == "draft" and SECRET not in upload.text
    assert client.put(path, json={**OFFER, "consent": False}).status_code == 409
    listed = client.put(path, json={**OFFER, "price": price})
    assert listed.status_code == 200, listed.text
    return listed.json()["id"]


def order(client, service, price=1, key=None, quote=None):
    if quote is None:
        listings = client.get(ROOT + "/directory").json()["services"]
        quote = next((s["quote"] for s in listings if s["id"] == service), "removed")
    return client.post(
        ROOT + "/tasks",
        json=dict(
            service_id=service,
            quote=quote,
            price=price,
            body="Can retries duplicate an order?",
            client_key=key or str(uuid4()),
        ),
    )


def act(client, job, action, body=None, key=None, version=None):
    if version is None:
        version = client.get(ROOT + "/tasks/" + job).json().get("version", 1)
    return client.post(
        ROOT + "/tasks/" + job,
        json=dict(action=action, version=version, body=body, client_key=key or str(uuid4())),
    )


def until(client, job, status):
    for _ in range(150):
        state = client.get(ROOT + "/tasks/" + job).json()
        if state["status"] == status:
            return state
        time.sleep(0.02)
    pytest.fail(str(state))


def test_hosted_earn_and_reuse(market):
    a, b, requests, replies = market
    assert workspace(a)["wallet"]["available"] == 100
    service = publish(a)
    public = b.get(ROOT + "/directory")
    assert set(public.json()["services"][0]) == {
        "id",
        "author",
        "title",
        "offer",
        "needs",
        "price",
        "quote",
        "runtime",
        "audience",
        "specialist",
        "accepted_count",
    }
    assert SECRET not in public.text and not requests
    key = str(uuid4())
    job = order(b, service, key=key).json()["id"]
    assert order(b, service, key=key).json()["id"] == job
    assert workspace(a)["wallet"]["pending"] == 0.5
    assert workspace(b)["wallet"]["held"] == 1
    assert act(b, job, "approve").status_code == 403
    assert not requests
    replies.extend(
        json.dumps(dict(type=k, body=v))
        for k, v in [
            ("question", "Which key stays the same?"),
            ("delivery", "Reuse an order key."),
            ("delivery", "Store the key first."),
            ("delivery", "Test a retry."),
        ]
    )
    assert act(a, job, "approve").json()["status"] == "accepted"
    until(b, job, "needs_input")
    assert workspace(b)["wallet"]["available"] == 100
    assert workspace(a)["wallet"]["pending"] == 0
    assert act(b, job, "reply", "The cart ID.").is_success
    until(b, job, "delivered")
    assert act(b, job, "revise", "Include the database.").is_success
    result = until(b, job, "delivered")
    assert result["messages"][-1]["body"] == "Store the key first."
    assert SECRET in str(requests[0]) and SECRET not in str(result)
    assert act(a, job, "accept").status_code == 403
    assert workspace(b)["wallet"]["available"] == 98
    assert workspace(a)["wallet"]["earned"] == 1
    assert result["billing"]["turns"] == 2
    key = str(uuid4())
    for _ in range(2):
        assert (
            act(b, job, "accept", key=key, version=result["version"]).json()["status"]
            == "completed"
        )
    assert act(b, job, "cancel", key=key).status_code == 409
    assert workspace(a)["wallet"]["available"] == 101
    reverse = order(a, publish(b)).json()["id"]
    assert act(b, reverse, "approve").is_success
    until(a, reverse, "delivered")
    assert act(a, reverse, "accept").is_success
    for client, available, earned, spent in [(a, 100, 1, 1), (b, 98.5, 0.5, 2)]:
        ledger = workspace(client)["wallet"]
        assert (ledger["available"], ledger["earned"], ledger["spent"]) == (
            available,
            earned,
            spent,
        )
        assert ledger["held"] == ledger["pending"] == 0
        assert len(ledger["activity"]) == 5
        assert sum(i["status"] == "released" for i in ledger["activity"]) == 1


def test_owner_isolation_and_paused_work(market):
    a, b, requests, _ = market
    outsider = signup(a.app, "observer")
    service = publish(a)
    url = ROOT + "/skills/" + service
    assert b.put(url, json=OFFER).status_code == 404
    assert b.delete(url).status_code == 404
    assert a.delete(url).status_code == 409
    assert order(a, service).status_code == 409
    assert order(b, service, 4).status_code == 409
    assert order(b, service, True).status_code == 422
    assert (
        a.put(
            url, headers={"X-Hivelane-Account": b.headers["X-Hivelane-Account"]}, json=OFFER
        ).status_code
        == 409
    )
    job = order(b, service).json()["id"]
    assert outsider.get(ROOT + "/tasks/" + job).status_code == 404
    assert act(outsider, job, "approve").status_code == 404
    assert not workspace(outsider)["tasks"]
    assert act(b, job, "accept").status_code == 409
    for client, name in [(a, "author"), (b, "client")]:
        assert (
            client.post(
                "/api/account/delete",
                json={"username": name, "current_password": "synthetic-passphrase"},
            ).status_code
            == 409
        )
    assert a.put(url, json={**OFFER, "price": 2}).status_code == 422
    assert a.put(url, json={**OFFER, "price": True}).status_code == 422
    assert a.put(url, json={**OFFER, "status": "paused", "consent": False}).is_success
    assert not b.get(ROOT + "/directory").json()["services"]
    assert order(b, service, 2).status_code == 409
    assert a.delete(url).status_code == 409
    assert act(a, job, "decline").json()["price"] == 1
    assert workspace(b)["wallet"]["available"] == 100
    assert not requests
    assert a.delete(url).is_success
    assert workspace(a)["skills"] == []
    assert b.get(ROOT + "/tasks/" + job).json()["status"] == "declined"
    with a.app.state.auth.database.connect() as c:
        assert c.execute("SELECT cipher FROM hosted_skills").fetchone()[0] is None


def test_hosted_private_file_and_output_guard(market):
    a, b, requests, replies = market
    for name, raw in [
        ("thing.py", DOC),
        ("SKILL.md", b"\xff"),
        ("SKILL.md", b"API_KEY=synthetic"),
        ("SKILL.md", b"\0"),
        ("../SKILL.md", DOC),
        ("SKILL.md", b" "),
    ]:
        assert a.post(ROOT + "/skills", files={"file": (name, raw)}).status_code == 422
    for size in (262145, 280000):
        assert (
            a.post(ROOT + "/skills", files={"file": ("SKILL.md", b"a" * size)}).status_code == 413
        )
    service = publish(a)
    with a.app.state.auth.database.connect() as c:
        cipher = c.execute("SELECT cipher FROM hosted_skills").fetchone()[0]
        assert SECRET.encode() not in cipher
    job = order(b, service).json()["id"]
    assert act(b, job, "cancel").is_success
    assert act(a, job, "approve").status_code == 409 and not requests
    replies.extend(
        [
            json.dumps(dict(type="delivery", body=SECRET)),
            json.dumps(dict(type="delivery", body="\ud800")),
            "malformed",
        ]
    )
    for _ in range(3):
        job = order(b, service).json()["id"]
        assert act(a, job, "approve").is_success
        result = until(b, job, "failed")
        assert SECRET not in str(result)
        assert workspace(b)["wallet"]["available"] == 100
        assert workspace(a)["wallet"]["earned"] == 0
    assert len(requests) == 3


def test_disabled_has_no_spend_path(tmp_path):
    with TestClient(
        create_app(Settings(data_dir=tmp_path, password_signup_enabled=True))
    ) as client:
        assert client.get(ROOT + "/workspace").status_code == 401
        assert client.get(ROOT + "/directory").json() == {"services": []}
        a = signup(client.app, "author")
        assert not workspace(a)["enabled"]
        assert a.post(ROOT + "/skills", files={"file": ("SKILL.md", DOC)}).status_code == 503
        assert order(a, "not-a-service").status_code == 503


def test_stale_quote_and_stale_delivery(market):
    a, b, requests, replies = market
    service = publish(a)
    quote = b.get(ROOT + "/directory").json()["services"][0]["quote"]
    assert a.put(
        ROOT + "/skills/" + service, json={**OFFER, "offer": "Different deliverable"}
    ).is_success
    assert order(b, service, quote=quote).status_code == 409
    assert workspace(b)["wallet"]["held"] == 0
    job = order(b, service).json()["id"]
    replies.extend(
        json.dumps({"type": kind, "body": text})
        for kind, text in [
            ("delivery", "First result"),
            ("delivery", "Second result"),
            ("question", "Any more context?"),
        ]
    )
    act(a, job, "approve").raise_for_status()
    v1 = until(b, job, "delivered")["version"]
    act(b, job, "revise", "Add a test").raise_for_status()
    until(b, job, "delivered")
    assert act(b, job, "accept", version=v1).status_code == 409
    assert workspace(b)["wallet"]["held"] == 0
    act(b, job, "revise", "Include two cases").raise_for_status()
    result = until(b, job, "delivered")
    assert result["messages"][-1]["role"] == "system" and not result["can_cancel"]
    assert act(b, job, "cancel").status_code == 409
    assert act(b, job, "accept").is_success
    assert workspace(b)["wallet"]["spent"] == 2
    assert len(requests) == 3


def test_cancel_during_inference_and_disabled_revision(market, monkeypatch):
    from threading import Event

    from hivelane.modules.hosted import runner

    a, b, _, replies = market
    service = publish(a)
    job = order(b, service).json()["id"]
    started, complete = Event(), Event()

    def late(*args):
        started.set()
        complete.wait(15)
        return "delivery", "Customer cancelled before this arrived"

    try:
        with monkeypatch.context() as patch:
            patch.setattr(runner, "generate", late)
            act(a, job, "approve").raise_for_status()
            assert started.wait(8)
            act(b, job, "cancel").raise_for_status()
    finally:
        complete.set()
    assert workspace(b)["wallet"]["available"] == 100
    second = order(b, service).json()["id"]
    replies.append(json.dumps({"type": "delivery", "body": "The first delivered version"}))
    act(a, second, "approve").raise_for_status()
    until(b, second, "delivered")
    assert len(until(b, job, "cancelled")["messages"]) == 1
    monkeypatch.setattr(runner, "process", lambda *args: False)
    act(b, second, "revise", "Clarify the outcome.").raise_for_status()
    runner.recover_disabled(a.app.state.auth.database)
    assert until(b, second, "delivered")["messages"][-1]["role"] == "system"
    act(b, second, "accept").raise_for_status()
    assert workspace(a)["wallet"]["available"] == 100.5


def test_repeated_model_question_releases_hold(market):
    a, b, _, replies = market
    job = order(b, publish(a)).json()["id"]
    replies.extend(
        json.dumps({"type": "question", "body": body})
        for body in ["What is the cart_id?", "What is the cart ID?"]
    )
    act(a, job, "approve").raise_for_status()
    until(b, job, "needs_input")
    act(b, job, "reply", "The value is 395.").raise_for_status()
    until(b, job, "failed")
    assert workspace(b)["wallet"]["available"] == 100
    assert workspace(a)["wallet"]["pending"] == 0


def test_hosted_upload_capacity_and_burst_are_per_owner(market, monkeypatch):
    from hivelane.modules.hosted import service

    a, b, _, _ = market
    monkeypatch.setattr(service, "MAX_SKILLS", 1)
    monkeypatch.setattr(service, "UPLOADS_PER_HOUR", 3)
    url = ROOT + "/skills"
    files = {"file": ("SKILL.md", DOC)}
    first = a.post(url, files=files)
    assert first.status_code == 201
    assert a.post(url, files=files).status_code == 409
    assert a.delete(url + "/" + first.json()["id"]).is_success
    second = a.post(url, files=files)
    assert second.status_code == 201
    assert a.delete(url + "/" + second.json()["id"]).is_success
    assert a.post(url, files=files).status_code == 429
    assert b.post(url, files=files).status_code == 201
    assert not workspace(a)["skills"]
