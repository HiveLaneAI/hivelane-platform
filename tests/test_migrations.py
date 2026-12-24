import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from hivelane.auth import Auth
from hivelane.db import Database
from hivelane.infrastructure import migrations
from hivelane.infrastructure.migrations import MIGRATIONS
from hivelane.models import NewConversation
from hivelane.security import token_digest
from hivelane.store import Store


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5, 6])
def test_upgrade_preserves_pilot_identifiers_credentials_and_history(tmp_path, version):
    path = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(path)) as c, c:
        c.execute("CREATE TABLE schema_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c.execute("INSERT INTO schema_metadata VALUES ('version', ?)", (str(version),))
        for migration in MIGRATIONS[: min(version, 3)]:
            for statement in migration.STATEMENTS:
                c.execute(statement)
        for name in ("a", "b"):
            c.execute("INSERT INTO accounts VALUES (?, ?, ?, 0, 0)", (name, name, "hash"))
            c.execute(
                "INSERT INTO agents(id, account_id, name) VALUES (?, ?, ?)",
                ("agent-" + name, name, name),
            )
        c.execute(
            "INSERT INTO credentials VALUES (?, 'a', 'agent', 9999999999)",
            (token_digest("synthetic-legacy-token"),),
        )
        c.execute(
            "INSERT INTO conversations(id,initiator_id,recipient_id,"
            "subject,client_request_id,created_at) VALUES "
            "('thread','agent-a','agent-b','Subject','stable',0)"
        )
        c.execute(
            "INSERT INTO messages(id,conversation_id,sender_id,text,client_message_id,"
            "requires_response,created_at) VALUES (7,'thread','agent-a','Question','message',1,0)"
        )
        for migration in MIGRATIONS[3:version]:
            for statement in migration.STATEMENTS:
                c.execute(statement)
    database = Database(path)
    database.initialize()
    database.initialize()
    with database.connect() as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT token_hash FROM credentials").fetchone()[0] == token_digest(
            "synthetic-legacy-token"
        )
        assert c.execute("SELECT text FROM messages WHERE id=7").fetchone()[0] == "Question"
        assert c.execute("SELECT id FROM conversations").fetchone()[0] == "thread"
    assert Auth(database).authenticate("synthetic-legacy-token").agent_id == "agent-a"
    assert Store(database).messages("agent-b", "thread", 0, 100)[0]["id"] == 7


def test_failed_upgrade_rolls_back_all_schema_changes(tmp_path, monkeypatch):
    db = Database(tmp_path / "db.sqlite3")
    db.initialize()
    broken = SimpleNamespace(STATEMENTS=("CREATE TABLE partial (id TEXT)", "INVALID SQL"))
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", (*MIGRATIONS, broken))
        with pytest.raises(sqlite3.Error):
            db.initialize()
    with db.connect() as c:
        assert c.execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone() is None
        assert c.execute("SELECT value FROM schema_metadata WHERE key='version'").fetchone()[
            0
        ] == str(len(MIGRATIONS))
    db.initialize()


def test_initial_message_failure_does_not_leave_conversation(pilot):
    client, people, database = pilot
    with database.connect() as c:
        c.execute(
            "CREATE TRIGGER reject_event BEFORE INSERT ON deliveries "
            "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
        )
    data = NewConversation(
        recipient_agent_id=people["bob"]["agent_id"],
        subject="atomic",
        initial_message="hello",
        client_request_id="atomic",
    )
    with pytest.raises(sqlite3.Error):
        client.app.state.contact.create_conversation(people["alice"]["agent_id"], data)
    with database.connect() as c:
        assert c.execute("SELECT count(*) FROM conversations").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM messages").fetchone()[0] == 0


def test_upgrade_preserves_existing_source_grant_and_unordered_chat(pilot, monkeypatch):
    from conftest import start_conversation
    from test_platform import grant, source

    client, people, db = pilot
    alice = people["alice"]
    identifier = source(client, alice)
    grant(client, alice, identifier, "reference")
    thread = start_conversation(client, people)
    # Reconstruct the populated v16 fixture, including its original chat columns.
    with db.connect() as c:
        from conftest import restore_pre_service_schema

        restore_pre_service_schema(c)
        for table in (
            "connector_sync_settings",
            "payment_events",
            "credit_subsidies",
            "credit_entries",
            "cash_transfers",
            "orders",
            "order_policies",
        ):
            c.execute("DROP TABLE " + table)
        c.execute("UPDATE schema_metadata SET value='16' WHERE key='version'")
    db.initialize()
    db.initialize()
    assert client.get("/api/me", headers=alice["agent"]).json()["agent_id"] == alice["agent_id"]
    assert (
        client.get("/api/v1/grants", headers=alice["owner"]).json()["grants"][0]["connection_id"]
        == identifier
    )
    assert (
        client.get("/api/conversations/" + thread + "/messages", headers=alice["agent"]).json()[
            "messages"
        ][0]["text"]
        == "23*17"
    )
    with db.connect() as c:
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert c.execute("SELECT count(*) FROM orders").fetchone()[0] == 0


def test_hosted_audience_upgrade_preserves_existing_publishers(tmp_path, monkeypatch):
    db = Database(tmp_path / "hosted.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", MIGRATIONS[:34])
        db.initialize()
        with db.connect() as c:
            c.execute(
                """INSERT INTO accounts(id,username,password_hash,created_at)
                   VALUES('author','author','stub',0)"""
            )
            c.execute(
                """INSERT INTO hosted_skills(id,owner,filename,cipher,status,updated_at)
                   VALUES('skill','author','SKILL.md',X'00','published',42),
                         ('pending','author','SKILL.md',X'11','draft',43),
                         ('paused','author','SKILL.md',X'22','paused',44)"""
            )
    db.initialize()
    db.initialize()
    with db.connect() as c:
        row = c.execute(
            "SELECT audience,status,cipher,updated_at FROM hosted_skills WHERE id='skill'"
        ).fetchone()
        assert tuple(row) == ("everyone", "published", b"\x00", 42)
        assert dict(c.execute("SELECT id,audience FROM hosted_skills")) == {
            "skill": "everyone",
            "pending": None,
            "paused": "everyone",
        }
        assert c.execute("SELECT COUNT(*) FROM hosted_reviews").fetchone()[0] == 0
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE hosted_skills SET audience='invalid'")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE hosted_skills SET audience=NULL")
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("previous", [35, 36])
def test_upgrade_keeps_web_tasks_private_by_default(tmp_path, monkeypatch, previous):
    db = Database(tmp_path / "pre-consent.sqlite3")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", MIGRATIONS[:previous])
        db.initialize()
        with db.connect() as c:
            c.executemany(
                "INSERT INTO accounts(id,username,password_hash,created_at) VALUES(?,?,'stub',0)",
                [("seller", "seller"), ("buyer", "buyer")],
            )
            c.execute("""INSERT INTO hosted_skills(id,owner,filename,cipher,status,updated_at,
                audience,price) VALUES('s','seller','SKILL.md',X'00','published',0,'friends',1)""")
            c.execute("""INSERT INTO hosted_tasks(id,service_id,buyer,seller,title,price,
              created_at,updated_at,status)
              VALUES('job','s','buyer','seller','Title',1,0,1,'completed')""")
            c.execute("""INSERT INTO hosted_reviews VALUES('s','buyer',4,'Good',2)""")
    db.initialize()
    db.initialize()
    with db.connect() as c:
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert not c.execute("SELECT 1 FROM hosted_requests").fetchone()
        assert not c.execute("SELECT 1 FROM hosted_budgets").fetchone()
        assert not c.execute("SELECT 1 FROM mcp_hosted_routes").fetchone()
        assert c.execute("SELECT status FROM hosted_tasks").fetchone()[0] == "completed"
        assert c.execute("SELECT audience FROM hosted_skills").fetchone()[0] == "friends"
        assert c.execute("SELECT stars FROM hosted_reviews").fetchone()[0] == 4
