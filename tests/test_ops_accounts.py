"""Only a signed-in instance administrator can apply and correct account labels."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest
from test_account_settings import CONFIRM, sign_in

from hivelane.db import Database
from hivelane.infrastructure import migrations

ROOT = "/api/admin/ops"
LIST = ROOT + "/accounts"
LABELS = ROOT + "/classifications"


def history(uid):
    return f"{LIST}/{uid}/history"


@pytest.fixture
def admin(pilot):
    web, users, db = pilot
    web.app.state.settings = replace(web.app.state.settings, admin_users=("alice",))
    sign_in(web)
    with db.connect() as c:
        ids = dict(c.execute("SELECT username,id FROM accounts"))
    body = {
        "operator_id": ids["alice"],
        "batch_id": "qa-batch-1",
        "reason_code": "initial",
        "changes": [
            {"account_id": ids["bob"], "version": 0, "segment": "test"},
            {"account_id": ids["charlie"], "version": 0, "segment": "external"},
        ],
    }
    return web, users, db, ids, body


def test_administrator_browser_session_only(admin):
    web, users, db, ids, body = admin
    paths = [LIST, history(ids["bob"])]
    for headers, status in [
        ({"X-Hivelane-Client": ""}, 401),
        (users["alice"]["owner"], 403),
        (users["alice"]["agent"], 403),
        ({"X-Hivelane-Actor": users["alice"]["agent_id"]}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"Origin": "https://elsewhere.invalid"}, 403),
        ({"X-Hivelane-Account": ids["bob"]}, 409),
    ]:
        for url in paths:
            assert web.get(url, headers=headers).status_code == status
        assert web.post(LABELS, headers=headers, json=body).status_code == status
    assert web.post(LABELS, json=body | {"operator_id": ids["bob"]}).status_code == 409
    sign_in(web, "bob")
    for url in paths:
        assert web.get(url).status_code == 403
    assert web.post(LABELS, json=body | {"operator_id": ids["bob"]}).status_code == 403
    with db.connect() as c:
        assert not c.execute("SELECT * FROM classification").fetchall()


def test_current_members_closed_members_and_no_system_accounts(admin):
    web, _, db, ids, body = admin
    with db.connect() as c:
        c.execute("""INSERT INTO accounts(id,username,password_hash,created_at)
                     VALUES('hivelane-connection-check','probe','x',1),('other','!system','x',2)""")
    result = web.get(LIST)
    result.raise_for_status()
    assert "no-store" in result.headers["cache-control"]
    rows = result.json()["accounts"]
    assert result.json()["operator_id"] == ids["alice"]
    assert {r["username"] for r in rows} == {"alice", "bob", "charlie"}
    assert all(
        set(r) == {"account_id", "username", "closed", "created_at", "segment", "version"}
        and r["segment"] == "pending"
        and not r["closed"]
        and r["version"] == 0
        for r in rows
    )
    assert web.get(LIST + "?offset=1").json()["accounts"] == rows[1:]
    assert web.get(LIST + "?segment=unlisted").status_code == 422
    assert web.get(LIST + "?status=invalid").status_code == 422
    assert web.get(LIST + "?offset=-1").status_code == 422
    assert web.get(LIST + "?status=closed").json()["accounts"] == []
    for uid in ("hivelane-connection-check", "other", "missing"):
        assert web.get(history(uid)).status_code == 404
        bad = [body["changes"][0], dict(account_id=uid, version=0, segment="internal")]
        assert web.post(LABELS, json=body | {"changes": bad}).status_code == 404
    assert web.get(history(ids["bob"])).json()["history"] == []
    sign_in(web, "bob")
    web.post("/api/account/delete", json=CONFIRM | {"username": "bob"}).raise_for_status()
    sign_in(web)
    web.post(LABELS, json=body).raise_for_status()
    (gone,) = web.get(LIST + "?status=closed&segment=test").json()["accounts"]
    assert gone["closed"] and gone["username"] is None and gone["account_id"] == ids["bob"]
    assert web.get(LIST + "?status=open&segment=test").json()["accounts"] == []


def test_batches_are_atomic_versioned_and_replayable(admin):
    web, _, db, ids, body = admin
    first = web.post(LABELS, json=body)
    first.raise_for_status()
    assert web.post(LABELS, json=body | {"changes": body["changes"][::-1]}).json() == first.json()
    assert web.post(LABELS, json=body | {"reason_code": "verified"}).status_code == 409
    assert web.post(LABELS, json=body | {"changes": body["changes"][:1]}).status_code == 409
    first_change, second_change = body["changes"]
    correct = first_change | {"version": 1, "segment": "internal"}
    edit = dict(body, batch_id="correction-1", reason_code="correction", changes=[correct])
    assert web.post(LABELS, json=edit | {"changes": [correct, second_change]}).status_code == 409
    assert web.get(LIST + "?segment=internal").json()["accounts"] == []
    web.post(LABELS, json=edit).raise_for_status()
    assert web.post(LABELS, json=body).json() == first.json()
    (row,) = web.get(LIST + "?segment=internal").json()["accounts"]
    assert row["username"] == "bob" and row["version"] == 2
    entries = web.get(history(ids["bob"])).json()["history"]
    assert [(e["version"], e["segment"], e["reason_code"]) for e in entries] == [
        (2, "internal", "correction"),
        (1, "test", "initial"),
    ]
    assert web.get(history(ids["bob"]) + "?offset=1").json()["history"] == entries[1:]
    assert all(e["admin_id"] == ids["alice"] and e["changed_at"] > 0 for e in entries)
    assert web.get(LIST + "?segment=test").json()["accounts"] == []
    with db.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM classification").fetchone()[0] == 3
        for sql in (
            "UPDATE classification SET segment='internal'",
            "DELETE FROM classification",
            "INSERT OR REPLACE INTO classification SELECT * FROM classification",
            "INSERT INTO classification SELECT account_id,999,segment,1,admin_id,"
            "'other-batch',reason_code FROM classification LIMIT 1",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                c.execute(sql)


def test_batch_validation_and_concurrent_edits(admin):
    web, _, _, _, body = admin
    a, b = body["changes"]
    for data in [
        {"batch_id": ""},
        {"reason_code": "free-text"},
        {"changes": []},
        {"changes": [a] * 101},
        {"changes": [a, b, a]},
        {"changes": [a | {"version": True}]},
        {"changes": [b | {"version": -1}]},
        {"changes": [a | {"segment": "tester"}]},
        {"changes": [a | {"extra": "field"}]},
    ]:
        assert web.post(LABELS, json=body | data).status_code == 422
    barrier = Barrier(2)

    def update(i):
        barrier.wait(timeout=5)
        return web.post(LABELS, json=body | {"batch_id": f"concurrent-{i}"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(update, [0, 1])) == [200, 409]
    assert len(web.get(LIST + "?segment=test").json()["accounts"]) == 1


@pytest.mark.parametrize("previous", [0, 42])
def test_schema_43_is_additive_and_preserves_existing_members(tmp_path, monkeypatch, previous):
    db = Database(tmp_path / "ops.sqlite3")
    if previous:
        with monkeypatch.context() as patch:
            patch.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:previous])
            db.initialize()
        with db.connect() as c:
            c.execute("""INSERT INTO accounts(id,username,password_hash,created_at)
                         VALUES('legacy','legacy','x',1)""")
            c.execute("INSERT INTO login_event VALUES('event','legacy','login','password',2)")
    db.initialize()
    db.initialize()
    with db.connect() as c:
        assert (
            int(c.execute("SELECT value FROM schema_metadata WHERE key='version'").fetchone()[0])
            >= 43
        )
        assert not c.execute("SELECT * FROM classification").fetchall()
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        if previous:
            assert c.execute("SELECT id FROM accounts").fetchone()[0] == "legacy"
            assert c.execute("SELECT event_id FROM login_event").fetchone()[0] == "event"


def test_pages_and_idempotency_are_scoped_to_the_operator(admin):
    web, _, db, ids, body = admin
    with db.connect() as c:
        c.executemany(
            """INSERT INTO accounts(id,username,password_hash,created_at)
                         VALUES(?,?,'stub',1)""",
            [(f"x{i:02}", f"member{i}") for i in range(51)],
        )
    rows = web.get(LIST + "?segment=pending").json()
    more = web.get(LIST, params={"segment": "pending", "offset": rows["next_offset"]}).json()
    assert rows["next_offset"] == 50 and more["next_offset"] is None
    assert len(rows["accounts"]) == 50 and len(more["accounts"]) == 4
    assert len({r["account_id"] for r in rows["accounts"] + more["accounts"]}) == 54
    web.post(LABELS, json=body).raise_for_status()
    web.app.state.settings = replace(web.app.state.settings, admin_users=("alice", "charlie"))
    sign_in(web, "charlie")
    assert web.post(LABELS, json=body | {"operator_id": ids["charlie"]}).status_code == 409
    for i in range(1, 51):
        with db.connect() as c:
            c.execute(
                """INSERT INTO classification
                       VALUES(?,?,'pending',2,?,?,'correction')""",
                (ids["bob"], i + 1, ids["alice"], f"correction-{i}"),
            )
    first = web.get(history(ids["bob"])).json()
    more = web.get(history(ids["bob"]), params={"offset": first["next_offset"]}).json()
    assert first["next_offset"] == 50 and more["next_offset"] is None
    assert [row["version"] for row in first["history"] + more["history"]] == list(range(51, 0, -1))


def test_write_rechecks_the_session_inside_its_transaction(admin, monkeypatch):
    web, _, db, _, body = admin
    auth = web.app.state.auth
    original = auth.authenticate

    def sign_out_after_authorization(token):
        principal = original(token)
        with db.connect() as c:
            c.execute("DELETE FROM credentials WHERE account_id=?", (principal.account_id,))
        return principal

    monkeypatch.setattr(auth, "authenticate", sign_out_after_authorization)
    assert web.post(LABELS, json=body).status_code == 401
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM classification").fetchone()[0] == 0


def test_partial_writes_are_rolled_back_on_database_failure(admin):
    web, _, db, _, body = admin
    with db.connect() as c:
        c.execute("""CREATE TRIGGER abort_labels BEFORE INSERT ON classification
                   WHEN EXISTS(SELECT 1 FROM classification)
                   BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
    result = web.post(LABELS, json=body)
    assert result.status_code == 503 and "synthetic failure" not in result.text
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM classification").fetchone()[0] == 0
