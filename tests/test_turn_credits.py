"""Registration, pricing authority, immutable quotes and exact turn-level accounting."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from test_hosted import signup, workspace

from hivelane.config import Settings
from hivelane.errors import DomainError
from hivelane.main import create_app
from hivelane.modules.commerce import turns

ADMIN = "/api/admin/credits"
PUBLIC = "/api/v1/credits/policy"


def test_registration_and_versioned_admin_policy(tmp_path):
    app = create_app(
        Settings(data_dir=tmp_path, password_signup_enabled=True, admin_users=("operator",))
    )
    with TestClient(app) as public:
        before = signup(app, "customer")
        assert public.get(PUBLIC).json() == dict(
            version=1, signup_credits=100, turn_price=1, agent_reward=1, skill_reward=0.5
        )
        assert public.get(ADMIN).status_code == 401
        assert before.get(ADMIN).status_code == 403
        update = dict(version=1, signup_credits=12, agent_reward=0.85, skill_reward=0.33)
        assert before.put(ADMIN, json=update).status_code == 403
        name = "operator"
        app.state.store.create_account(name, "operator-password", name)
        initial = public.post(
            "/api/auth/login", json=dict(username=name, password="operator-password")
        ).json()
        change = public.post(
            "/api/auth/password",
            headers={"Authorization": "Bearer " + initial["access_token"]},
            json=dict(
                current_password="operator-password", new_password="changed-operator-password"
            ),
        ).json()
        admin = {"Authorization": "Bearer " + change["access_token"]}
        delegated = public.post("/api/auth/agent-token", headers=admin).json()
        assert (
            public.put(
                ADMIN, headers={"Authorization": "Bearer " + delegated["access_token"]}, json=update
            ).status_code
            == 403
        )
        for field, bad in [
            ("signup_credits", -1),
            ("signup_credits", True),
            ("signup_credits", 10001),
            ("skill_reward", 1.01),
            ("skill_reward", 0.005),
            ("agent_reward", False),
            ("agent_reward", "1"),
            ("agent_reward", -1),
        ]:
            assert public.put(ADMIN, headers=admin, json={**update, field: bad}).status_code == 422
        saved = public.put(ADMIN, headers=admin, json=update)
        assert saved.status_code == 200, saved.text
        assert saved.json()["version"] == 2
        assert saved.json()["history"][0]["updated_by"] == name
        assert public.put(ADMIN, headers=admin, json=update).status_code == 409
        assert len(public.get(ADMIN, headers=admin).json()["history"]) == 2
        assert public.get(PUBLIC).json()["skill_reward"] == 0.33
        after = TestClient(
            app, base_url="https://hivelane.test", headers={"X-Hivelane-Client": "browser"}
        )
        after.post(
            "/api/auth/register/password",
            json=dict(username="second", password="synthetic-passphrase"),
        ).raise_for_status()
        assert workspace(after)["wallet"]["available"] == 12
        old = workspace(before)["wallet"]
        assert old["available"] == 100 and old["earned"] == 0
        assert old["activity"][0]["channel"] == "signup"
        assert before.post(
            "/api/auth/login", json=dict(username="customer", password="synthetic-passphrase")
        ).is_success
        assert workspace(before)["wallet"] == old
        with app.state.auth.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            assert not turns.grant_signup(c, workspace(before)["account_id"])
            assert turns.summary(c, workspace(before)["account_id"])["available"] == 100


def test_concurrent_last_credit_snapshot_and_exact_split(pilot):
    _, _, db = pilot
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        a, b = [
            c.execute("SELECT id FROM accounts WHERE username=?", (n,)).fetchone()[0]
            for n in ("alice", "bob")
        ]
        for n in range(99):
            key = f"skill:{n}"
            assert turns.reserve(c, key, a, b, "skill", "first", "Review")
            assert not turns.reserve(c, key, a, b, "skill", "first", "Review")
            assert turns.settle(c, key) and not turns.settle(c, key)
            assert not turns.release(c, key)
        assert turns.summary(c, a)["available"] == 1
        assert turns.summary(c, b)["earned"] == 49.5

    def hold(n):
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                turns.reserve(c, f"agent:{n}", a, b, "agent", "second", "Review")
                return f"agent:{n}"
            except DomainError as error:
                assert error.status_code == 409

    with ThreadPoolExecutor(max_workers=3) as workers:
        (key,) = filter(None, workers.map(hold, range(3)))
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        assert turns.summary(c, a)["available"] == 0
        assert turns.summary(c, b)["pending"] == 1
        turns.change_policy(c, "operator", 1, 0, 0.12, 0.72)
        assert turns.settle(c, key)
        assert turns.summary(c, b)["earned"] == 50.5
        assert turns.summary(c, a)["spent"] == 100
        with pytest.raises(DomainError):
            turns.reserve(c, "agent:101", a, b, "agent", "second", "Over budget")
        assert turns.reserve(c, "agent:102", b, a, "agent", "third", "Use earnings")
        assert turns.settle(c, "agent:102")
        assert turns.summary(c, a)["available"] == 0.72
        assert turns.summary(c, b)["available"] == 149.5
        assert (
            c.execute(
                "SELECT sum(hundredths) FROM credit_postings WHERE channel != 'signup'"
            ).fetchone()[0]
            == 0
        )
        assert (
            c.execute(
                "SELECT sum(hundredths) FROM credit_postings WHERE kind='platform'"
            ).fetchone()[0]
            == 4978
        )
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("UPDATE credit_turns SET state='released' WHERE turn_key=?", (key,))
        with pytest.raises(DomainError):
            turns.reserve(c, "agent:self", b, b, "agent", "self", "Not allowed")
        assert not turns.settle(c, "historical")


def test_failed_delivery_transaction_leaves_no_posting(pilot):
    _, _, db = pilot
    with db.connect() as c:
        a, b = [row[0] for row in c.execute("SELECT id FROM accounts LIMIT 2")]
        c.execute("BEGIN IMMEDIATE")
        turns.reserve(c, "agent:1", a, b, "agent", "demo", "Review")
    with pytest.raises(RuntimeError), db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        turns.settle(c, "agent:1")
        raise RuntimeError("delivery rolled back")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        assert turns.summary(c, a)["held"] == 1
        turns.release_thread(c, "agent", "demo")
        assert turns.summary(c, a)["available"] == 100 and turns.summary(c, b)["earned"] == 0
        assert not turns.settle(c, "agent:1")


def test_upgrade_keeps_existing_holds_and_requires_republication(tmp_path, monkeypatch):
    from hivelane.api.routers.hosted import Action
    from hivelane.db import Database
    from hivelane.infrastructure import migrations
    from hivelane.modules.commerce import hosted_credits
    from hivelane.modules.commerce.credits import fund
    from hivelane.modules.hosted import tasks

    db = Database(tmp_path / "old.sqlite")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:25])
        db.initialize()
    with db.connect() as c:
        c.executemany(
            """INSERT INTO accounts (id,username,password_hash,created_at)
                     VALUES(?,?,'legacy',1)""",
            [("client", "client"), ("author", "author")],
        )
        c.execute("""INSERT INTO hosted_skills(id,owner,filename,cipher,price,status,updated_at)
            VALUES('s','author','SKILL.md',x'0102',5,'published',1)""")
        c.execute("""INSERT INTO hosted_tasks(id,service_id,buyer,seller,title,price,created_at,
             updated_at,status,delivered_once) VALUES
             ('old','s','client','author','Review',5,1,1,'delivered',1)""")
    fund(db, "client", "purchased", 6, "legacy-funding")
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        hosted_credits.reserve(c, "old", "client", "author", 5)
    db.initialize()
    db.initialize()
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        assert c.execute("SELECT count(*) FROM credit_grants").fetchone()[0] == 2
        assert turns.summary(c, "client")["held"] == 5
        assert not turns.grant_signup(c, "client")
        assert tuple(c.execute("SELECT status,cipher FROM hosted_skills").fetchone()) == (
            "paused",
            b"\x01\x02",
        )
        assert turns.summary(c, "client")["available"] == 101
        turns.reserve(c, "agent:1", "client", "author", "agent", "task", "Review")
        assert turns.summary(c, "client")["available"] == 100
        data = Action(action="accept", client_key="accept", version=1)
        for _ in range(2):
            result = tasks.command(c, "client", "old", data, {"kiro": False, "local": False})
            assert result["status"] == "completed" and "billing" not in result
        assert turns.summary(c, "client")["available"] == 100
        assert turns.summary(c, "author")["earned"] == 5
        assert turns.settle(c, "agent:1")
        assert turns.summary(c, "author")["earned"] == 6
        assert turns.summary(c, "client")["spent"] == 6
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert turns.summary(c, "author")["available"] == 106


def test_legacy_grant_is_once_per_member_and_independent_of_later_pricing(tmp_path, monkeypatch):
    from hivelane.db import Database
    from hivelane.infrastructure import migrations

    db = Database(tmp_path / "accounts.sqlite")
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:26])
        db.initialize()
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        c.executemany(
            """INSERT INTO accounts (id,username,password_hash,created_at)
                VALUES(?,?,'legacy',1)""",
            [
                ("a", "alice"),
                ("b", "bob"),
                ("c", "existing"),
                ("closed", "~closed_01234567"),
                ("hivelane-connection-check", "!hivelane-connection-check"),
            ],
        )
        c.executemany(
            "INSERT INTO agents (id,account_id,name) VALUES(?,'a',?)",
            [("first", "First"), ("second", "Second")],
        )
        turns.change_policy(c, "operator", 1, 12, 0.4, 0.7)
        assert turns.grant_signup(c, "c")
    db.initialize()
    db.initialize()
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        grants = [
            tuple(row)
            for row in c.execute(
                "SELECT account_id, hundredths FROM credit_postings "
                "WHERE kind='signup' ORDER BY account_id"
            )
        ]
        assert grants == [("a", 10000), ("b", 10000), ("c", 1200)]
        assert not turns.grant_signup(c, "a")
        assert turns.policy(c)["signup_credits"] == 12
        assert turns.summary(c, "a")["available"] == 100
        assert turns.summary(c, "a")["earned"] == 0
        assert len(turns.activity(c, "a")) == 1
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
