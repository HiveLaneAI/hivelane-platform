"""A published hosted skill needs its own Fleet assignment, never an Agent lease."""

import asyncio
import json
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_hosted import OFFER, ROOT, SECRET, act, order, publish, signup, workspace

from hivelane.config import Settings
from hivelane.main import create_app
from hivelane.modules.hosted import fleet

WORKER = "kiro-test"
KEY = "test" * 12


@pytest.fixture
def peer(tmp_path):
    state = SimpleNamespace(ready=set(), checks=[], on_check=None, status=200)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.headers["Authorization"] == "Bearer " + KEY
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/v1/hosted/assign":
                assert set(data) == {"skill_id"}
                status, body = 200, dict(worker_id=WORKER, runtime="kiro")
            else:
                assert self.path == "/v1/hosted/readiness"
                assert set(data) == {"assignments"}
                rows = data["assignments"]
                assert 1 <= len(rows) <= 128
                assert all(row == dict(skill_id=row["skill_id"], worker_id=WORKER) for row in rows)
                state.checks.append([row["skill_id"] for row in rows])
                if state.on_check:
                    state.on_check()
                status = state.status
                body = {"ready": sorted(state.ready.intersection(state.checks[-1]))}
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            state.settings = Settings(
                data_dir=tmp_path,
                hosted_skill_key=Fernet.generate_key().decode(),
                password_signup_enabled=True,
                hosted_fleet_url=f"http://127.0.0.1:{server.server_port}",
                hosted_fleet_key=KEY,
                worker_availability="enforce",
            )
            yield state
        finally:
            server.shutdown()
            thread.join()


def test_runtime_loss_and_recovery_preserve_skills_tasks_and_command_receipts(peer):
    with TestClient(create_app(peer.settings)) as guest:
        seller, buyer = signup(guest.app, "author"), signup(guest.app, "buyer")
        skill, offline = publish(seller), publish(seller)
        peer.ready.add(skill)
        directory = guest.get(ROOT + "/directory").json()
        assert peer.checks == [[offline, skill]]
        assert buyer.get(ROOT + "/search").json() == directory
        (listing,) = directory["services"]
        assert listing["id"] == skill and "worker_id" not in listing
        assert SECRET not in str(directory)
        quote, key = listing["quote"], str(uuid4())
        before = workspace(buyer)
        peer.ready.clear()
        assert order(buyer, skill, quote=quote, key=key).status_code == 409
        assert peer.checks[-1] == [skill]
        assert guest.get(ROOT + "/directory").json() == {"services": []}
        assert workspace(buyer) == before
        assert all(s["status"] == "published" for s in workspace(seller)["skills"])
        peer.ready.add(skill)
        job = order(buyer, skill, quote=quote, key=key).json()["id"]
        assert workspace(buyer)["wallet"]["held"] == 1
        peer.status = 503
        assert guest.get(ROOT + "/directory").json() == {"services": []}
        assert order(buyer, skill, quote=quote).status_code == 409
        count = len(peer.checks)
        assert order(buyer, skill, quote=quote, key=key).json()["id"] == job
        assert act(buyer, job, "cancel").is_success
        assert len(peer.checks) == count
        assert workspace(buyer)["wallet"]["held"] == 0
        assert workspace(seller)["wallet"]["pending"] == 0


def test_pause_during_probe_rechecks_the_listing_without_holding_writer(peer):
    with TestClient(create_app(peer.settings)) as guest:
        author, buyer = signup(guest.app, "author"), signup(guest.app, "buyer")
        skill = publish(author)
        peer.ready.add(skill)
        quote = guest.get(ROOT + "/directory").json()["services"][0]["quote"]
        paused = []

        def pause():
            path = ROOT + "/skills/" + skill
            paused.append(author.put(path, json={**OFFER, "status": "paused"}).status_code)

        peer.on_check = pause
        assert order(buyer, skill, quote=quote).status_code == 409
        assert paused == [200]
        assert workspace(buyer)["tasks"] == []
        assert workspace(buyer)["wallet"]["held"] == 0


def test_batch_bound_and_invalid_responses_fail_closed(peer, monkeypatch):
    assignments = {str(uuid4()): WORKER for _ in range(260)}
    peer.ready.update(assignments)
    assert fleet.ready(peer.settings, assignments) == assignments
    assert [len(batch) for batch in peer.checks] == [128, 128, 4]
    skill = next(iter(assignments))
    for malformed in (
        {"ready": [skill, "foreign"]},
        {"ready": [skill, skill]},
        {"ready": [skill], "extra": True},
        {"ready": skill},
        {"ready": [None]},
    ):
        monkeypatch.setattr(fleet, "_call", lambda *args: malformed)
        assert fleet.ready(peer.settings, {skill: WORKER}) == {}


def test_local_skills_are_independent_of_fleet(peer):
    local = replace(
        peer.settings, hosted_fleet_url=None, hosted_fleet_key=None, hosted_model="fixture"
    )
    with TestClient(create_app(local)) as guest:
        skill = publish(signup(guest.app, "author"))
    with TestClient(create_app(replace(peer.settings, hosted_model="fixture"))) as guest:
        kiro = publish(signup(guest.app, "kiroauthor"))
        peer.status = 503
        (listing,) = guest.get(ROOT + "/directory").json()["services"]
        assert listing["id"] == skill and listing["runtime"] == "local"
        buyer = signup(guest.app, "buyer")
        assert order(buyer, skill, quote=listing["quote"]).is_success
        assert peer.checks == [[kiro]]


def test_concurrent_retry_during_probe_reserves_once(peer):
    with TestClient(create_app(peer.settings)) as guest:
        author, buyer = signup(guest.app, "author"), signup(guest.app, "buyer")
        skill = publish(author)
        peer.ready.add(skill)
        quote = guest.get(ROOT + "/directory").json()["services"][0]["quote"]
        key = str(uuid4())
        first = []

        def retry():
            peer.on_check = None
            first.append(order(buyer, skill, key=key, quote=quote).json()["id"])
            peer.ready.clear()

        peer.on_check = retry
        result = order(buyer, skill, key=key, quote=quote)
        assert result.is_success and [result.json()["id"]] == first
        snapshot = workspace(buyer)
        assert len(snapshot["tasks"]) == 1 and snapshot["wallet"]["held"] == 1


def test_scoped_mcp_discovery_tracks_public_directory(peer, monkeypatch):
    pytest.importorskip("mcp")
    import test_mcp_http as oauth

    monkeypatch.setattr(oauth, "PASSWORD", "synthetic-passphrase")
    config = replace(peer.settings, mcp_public_url=oauth.BASE)
    with TestClient(create_app(config), base_url=oauth.BASE) as guest:
        author, buyer = signup(guest.app, "author"), signup(guest.app, "alice")
        skill = publish(author)
        people = {"alice": buyer.get("/api/me").json()}
        _, grant = oauth.tokens(guest, people, scope="hivelane:discover")
        _, limited = oauth.tokens(guest, people, scope="hivelane:messages hivelane:services")

        async def find(sdk):
            return await sdk.call_tool("find_hosted_services", {})

        def lookup(token):
            return asyncio.run(oauth.mcp_session(guest, token["access_token"], find))

        assert lookup(limited).is_error and not peer.checks
        for ready in (True, False, True):
            peer.ready = {skill} if ready else set()
            expected = guest.get(ROOT + "/directory").json()
            assert bool(expected["services"]) == ready
            found = lookup(grant)
            assert not found.is_error and found.structured_content == expected
