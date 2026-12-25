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
