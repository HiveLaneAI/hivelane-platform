"""Login metrics count new owner authentications, independently of credential churn."""

import sqlite3
import time
from uuid import UUID

import pytest
from conftest import CHANGED_PASSWORD
from test_account_onboarding import onboarding as onboarding
from test_account_onboarding import register, verify_email
from test_browser_sessions import BROWSER, browser_login

from hivelane.db import Database
from hivelane.infrastructure import migrations


def test_signup_and_email_login_are_distinct_and_replays_do_not_count(onboarding):
    client, mail = onboarding
    member = register(client, mail, "member")
    assert client.delete("/api/auth/session").status_code == 204
    db = client.app.state.auth.database
    with db.connect() as c:
        c.execute("UPDATE email_challenges SET created_at=?", (time.time() - 60,))
    verify_email(client, mail, "member@fixture.invalid", "login")
    assert client.get("/api/me").json() == member
    assert client.get("/api/auth/session").json()["authenticated"]
    assert client.delete("/api/auth/session").status_code == 204
    with db.connect() as c:
        events = c.execute("SELECT * FROM login_event ORDER BY rowid").fetchall()
        assert [e["kind"] for e in events] == ["registration_session", "login"]
        assert set(events[0].keys()) == {"event_id", "account_id", "kind", "method", "at"}
        assert all(e["account_id"] == member["account_id"] for e in events)
        assert all(e["method"] == "email" and e["at"] > 0 for e in events)
        assert len({UUID(e["event_id"]) for e in events}) == 2


def test_password_logins_survive_rotation_and_skip_failures(pilot):
    client, people, db = pilot
    client.base_url = "https://testserver"
    # Fixture issues bearer owner sessions, rotates passwords and creates agent tokens.
    assert browser_login(client, password="wrong-password").status_code == 401
    assert browser_login(client).is_success
    for _ in range(2):
        client.get("/api/me", headers=people["alice"]["agent"]).raise_for_status()
    client.delete("/api/auth/session", headers=BROWSER).raise_for_status()
    with db.connect() as c:
        assert dict(
            c.execute(
                """SELECT username,count(*) FROM login_event e JOIN accounts a ON a.id=e.account_id
               WHERE e.method='password' AND e.kind='login' GROUP BY username"""
            )
        ) == {"alice": 2, "bob": 1, "charlie": 1}
        assert c.execute("SELECT count(*) FROM login_event").fetchone()[0] == 4


def test_event_and_credential_commit_together(pilot):
    client, _, db = pilot
    with db.connect() as c:
        before = c.execute("SELECT count(*) FROM credentials").fetchone()[0]
        c.execute("""CREATE TRIGGER abort_event AFTER INSERT ON login_event
                     BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="synthetic failure"):
        client.app.state.auth.login("alice", CHANGED_PASSWORD)
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM credentials").fetchone()[0] == before
        assert c.execute("SELECT count(*) FROM login_event").fetchone()[0] == 3


def test_migration_and_observation_boundaries(tmp_path, monkeypatch):
    from hivelane.modules.identity.login_events import summary

    db = Database(tmp_path / "staging.sqlite")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:41])
        db.initialize()
        with db.connect() as c:
            c.execute("""INSERT INTO accounts(id,username,password_hash,created_at)
                         VALUES('a','alice','stub',1),('b','bob','stub',1)""")
            c.execute("""INSERT INTO credentials(token_hash,account_id,kind,expires_at)
                         VALUES('stub','a','owner',9999999999)""")
            assert summary(c, 1, 10)["coverage"] == "not_collected"
    db.initialize()
    with db.connect() as c:
        start = float(
            c.execute(
                "SELECT value FROM schema_metadata WHERE key='login_events_since'"
            ).fetchone()[0]
        )
    db.initialize()
    with db.connect() as c:
        assert not c.execute("SELECT * FROM login_event").fetchall()
        assert c.execute("SELECT COUNT(*) FROM credentials").fetchone()[0] == 1
        historical = summary(c, start - 60, start)
        assert historical["coverage"] == "not_collected"
        assert historical["logins"] is historical["registration_sessions"] is None
        monkeypatch.setattr(time, "time", lambda: start + 120)
        assert summary(c, start, start + 120)["logins"] == 0
        c.executemany(
            "INSERT INTO login_event VALUES(?,?,?,?,?)",
            [
                ("r", "b", "registration_session", "email", start),
                ("1", "a", "login", "password", start),
                ("2", "a", "login", "google", start + 30),
                ("3", "b", "login", "email", start + 60),
            ],
        )
        c.execute("PRAGMA query_only=ON")
        assert summary(c, start, start + 60) == {
            "coverage": "complete",
            "window_seconds": 60,
            "covered_seconds": 60,
            "logins": 2,
            "login_users": 1,
            "last_success": start + 30,
            "registration_sessions": 1,
        }
        combined = summary(c, start - 60, start + 120)
        assert combined["coverage"] == "partial" and combined["covered_seconds"] == 120
        assert combined["login_users"] == 2 and combined["logins"] == 3
        assert summary(c, start, start + 120, account_id="b")["logins"] == 1
        assert summary(c, start, start + 200)["coverage"] == "partial"
        with pytest.raises(ValueError):
            summary(c, start, start)
