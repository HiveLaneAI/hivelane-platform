"""A browser logout or account closure can win the race for the SQLite writer."""

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_hosted import DOC, OFFER, ROOT, act, order, publish, until, workspace
from test_hosted import market as market


def before_write(monkeypatch, client, method, intervene):
    # The router has authenticated the request. Commit the competing operation
    # before the hosted module takes its writer lock, without thread timing.
    service = client.app.state.hosted
    original = getattr(service, method)

    def delayed(*args, **kwargs):
        intervene()
        return original(*args, **kwargs)

    monkeypatch.setattr(service, method, delayed)


def test_account_closed_before_write_cannot_leave_a_hold(market, monkeypatch):
    author, buyer, *_ = market
    service = publish(author)

    def close_account():
        response = buyer.post(
            "/api/account/delete",
            json={"username": "client", "current_password": "synthetic-passphrase"},
        )
        assert response.status_code == 204

    before_write(monkeypatch, buyer, "command", close_account)
    assert order(buyer, service).status_code == 401
    assert workspace(author)["wallet"]["pending"] == 0
    with buyer.app.state.auth.database.connect() as c:
        for table in ("hosted_holds", "hosted_tasks", "hosted_commands"):
            assert not c.execute(f"SELECT 1 FROM {table}").fetchone()


@pytest.mark.parametrize("browser", [True, False], ids=["cookie", "bearer"])
@pytest.mark.parametrize("method", ["upload", "edit", "delete", "command"])
def test_revoked_owner_cannot_modify_hosted_data(market, monkeypatch, browser, method):
    author, buyer, _, replies = market
    files = {"file": ("SKILL.md", DOC, "text/markdown")}
    if method == "command":
        job = order(buyer, publish(author)).json()["id"]
        replies.append(json.dumps({"type": "delivery", "body": "Use the same key."}))
        act(author, job, "approve").raise_for_status()
        delivery = until(buyer, job, "delivered")
        body = {"action": "accept", "client_key": str(uuid4()), "version": delivery["version"]}
        request = ("POST", ROOT + "/tasks/" + job, {"json": body})
        owner, name = buyer, "client"
    else:
        owner, name = author, "author"
        path = ROOT + "/skills"
        if method != "upload":
            path += "/" + author.post(path, files=files).json()["id"]
        request = {
            "upload": ("POST", path, {"files": files}),
            "edit": ("PUT", path, {"json": OFFER}),
            "delete": ("DELETE", path, {}),
        }[method]

    snapshot = workspace(owner)
    # Use a separate login for the mutation so the original owner can inspect
    # the unchanged draft, task and wallet after that login has been revoked.
    actor = TestClient(owner.app, base_url="https://hivelane.test")
    actor.headers["X-Hivelane-Account"] = snapshot["account_id"]
    if browser:
        actor.headers["X-Hivelane-Client"] = "browser"

    def sign_in():
        login = actor.post(
            "/api/auth/login", json={"username": name, "password": "synthetic-passphrase"}
        )
        login.raise_for_status()
        if not browser:
            actor.headers["Authorization"] = "Bearer " + login.json()["access_token"]

    sign_in()
    assert workspace(actor) == snapshot

    def sign_out():
        assert actor.delete("/api/auth/session").status_code == 204

    verb, path, kwargs = request
    with monkeypatch.context() as patch:
        before_write(patch, actor, method, sign_out)
        assert actor.request(verb, path, **kwargs).status_code == 401
    assert workspace(owner) == snapshot

    # The same request, including the original command key, is still usable
    # after explicit reauthentication. A rejected write consumed nothing.
    sign_in()
    actor.request(verb, path, **kwargs).raise_for_status()
