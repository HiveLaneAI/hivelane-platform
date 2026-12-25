"""Pause Argon2 to exercise SQLite writers and simultaneous login attempts."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event, current_thread

import pytest
from conftest import CHANGED_PASSWORD
from test_account_settings import CONFIRM, sign_in

from hivelane.errors import DomainError
from hivelane.modules.commerce import turns
from hivelane.security import DUMMY_PASSWORD, PASSWORDS


@contextmanager
def paused_login(auth, monkeypatch, username="alice"):
    started, resume = Event(), Event()
    verify = PASSWORDS.verify

    def slow_verify(password, encoded):
        if current_thread().name.startswith("paused-login"):
            assert (encoded == DUMMY_PASSWORD) == (username == "unknown")
            started.set()
            assert resume.wait(timeout=10)
        return verify(password, encoded)

    monkeypatch.setattr(PASSWORDS, "verify", slow_verify)
    with ThreadPoolExecutor(1, thread_name_prefix="paused-login") as pool:
        login = pool.submit(auth.login, username, CHANGED_PASSWORD)
        try:
            assert started.wait(timeout=5)
            yield login
        finally:
            resume.set()


@pytest.mark.parametrize("change", ["password", "username", "delete"])
def test_settlement_can_commit_and_credentials_are_rechecked_during_login(
    pilot, monkeypatch, change
):
    client, _, db = pilot
    sign_in(client)
    auth = client.app.state.auth
    with paused_login(auth, monkeypatch) as pending:
        with db.connect() as c:
            # Any write lock held around password verification fails immediately.
            c.execute("PRAGMA busy_timeout=0")
            c.execute("BEGIN IMMEDIATE")
            ids = dict(c.execute("SELECT username,id FROM accounts"))
            turns.reserve(c, "turn", ids["alice"], ids["bob"], "agent", "order", "Project")
            assert turns.settle(c, "turn")
        fields = {
            "password": {"new_password": "new-long-password"},
            "username": {"username": "renamed"},
            "delete": {"username": "alice"},
        }
        client.post("/api/account/" + change, json=CONFIRM | fields[change]).raise_for_status()
        with db.connect() as c:
            credentials = c.execute("SELECT count(*) FROM credentials").fetchone()[0]
            events = c.execute("SELECT count(*) FROM login_event").fetchone()[0]
    with pytest.raises(DomainError) as error:
        pending.result()
    assert error.value.status_code == 401
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM credentials").fetchone()[0] == credentials
        assert c.execute("SELECT count(*) FROM login_event").fetchone()[0] == events
        assert turns.summary(c, ids["alice"])["spent"] == 1


@pytest.mark.parametrize("username", ["alice", "unknown"])
def test_login_reserves_a_slot_before_verification_and_keeps_later_failures(
    pilot, monkeypatch, username
):
    client, _, db = pilot
    auth = client.app.state.auth

    def attempt(_):
        with pytest.raises(DomainError) as error:
            auth.login(username, "incorrect")
        return error.value.status_code

    with paused_login(auth, monkeypatch, username) as pending:
        with db.connect() as c:
            assert c.execute("SELECT count(*) FROM login_attempts").fetchone()[0] == 1
        with ThreadPoolExecutor(8) as pool:
            assert sorted(pool.map(attempt, range(8))) == [401] * 4 + [429] * 4

    if username == "alice":
        assert pending.result()["kind"] == "owner"
        assert attempt(0) == 401
    else:
        with pytest.raises(DomainError) as error:
            pending.result()
        assert error.value.status_code == 401
    assert attempt(0) == 429
    with db.connect() as c:
        c.execute("UPDATE login_attempts SET attempted_at=attempted_at-301")
    assert attempt(0) == 401


@pytest.mark.parametrize("operation", ["active-agent", "agent-token"])
@pytest.mark.parametrize("change", ["password", "logout"])
def test_a_request_waiting_behind_a_revocation_cannot_issue_a_credential(
    pilot, monkeypatch, operation, change
):
    """The session is valid when the request arrives and revoked before it can write."""
    client, people, db = pilot
    auth, alice = client.app.state.auth, people["alice"]
    stolen = alice["owner"]
    name = {"active-agent": "select_agent", "agent-token": "rotate_agent_token"}[operation]
    issue = getattr(auth, name)

    def revoked_first(*args):
        if change == "password":
            principal = auth.authenticate(stolen["Authorization"].removeprefix("Bearer "))
            auth.change_password(principal, CHANGED_PASSWORD, "new-long-password")
        else:
            client.delete("/api/auth/session", headers=stolen).raise_for_status()
        return issue(*args)

    monkeypatch.setattr(auth, name, revoked_first)
    path, body = {
        "active-agent": ("/api/v1/identity/active-agent", {"agent_id": alice["agent_id"]}),
        "agent-token": ("/api/auth/agent-token", None),
    }[operation]
    with db.connect() as c:
        before = {row[0] for row in c.execute("SELECT token_hash FROM credentials")}
    response = client.post(path, headers=stolen, json=body)
    assert response.status_code == 401 and "access_token" not in response.text
    with db.connect() as c:
        added = c.execute(
            """SELECT c.kind,c.token_hash FROM credentials c
               JOIN accounts a ON a.id=c.account_id WHERE a.username='alice'"""
        ).fetchall()
    # Only the session returned to the member who changed the password is new.
    fresh = [row["kind"] for row in added if row["token_hash"] not in before]
    assert fresh == (["owner"] if change == "password" else [])


def test_agent_selection_and_token_rotation_still_work_for_a_live_session(pilot):
    client, people, _ = pilot
    alice = people["alice"]
    selected = client.post(
        "/api/v1/identity/active-agent",
        headers=alice["owner"],
        json={"agent_id": alice["agent_id"]},
    )
    assert selected.status_code == 200
    owner = {"Authorization": "Bearer " + selected.json()["access_token"]}
    rotated = client.post("/api/auth/agent-token", headers=owner)
    assert rotated.status_code == 200
    agent = {"Authorization": "Bearer " + rotated.json()["access_token"]}
    assert client.get("/api/me", headers=agent).json()["agent_id"] == alice["agent_id"]
    assert client.get("/api/me", headers=alice["agent"]).status_code == 401
    # An Agent token never becomes an owner session.
    assert client.post("/api/auth/agent-token", headers=agent).status_code == 403
