"""Friend invites work independently of email, selected Agents and the hosted MCP."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from hivelane.auth import Auth
from hivelane.config import Settings
from hivelane.main import create_app
from hivelane.modules.identity.members import create_member

BASE = "/api/account/friend-invites"
CONTACTS = "/api/account/contacts"
ORIGIN = "https://local.test"
BROWSER = {"X-Hivelane-Client": "browser"}
UNAVAILABLE = {"status": "unavailable"}


def users(db, count, first=0):
    with db.connect() as c:
        for i in range(first, first + count):
            name = f"person{i}"
            who = create_member(c, name, "Private Display", f"{name}@fixture.invalid")
            token = Auth.issue(c, who, "owner")["access_token"]
            yield {"Authorization": "Bearer " + token, "X-Hivelane-Account": who}


@pytest.fixture
def network(tmp_path):
    app = create_app(
        Settings(
            data_dir=tmp_path, site_origin=ORIGIN, friend_invite_key=Fernet.generate_key().decode()
        )
    )
    with TestClient(app, base_url=ORIGIN) as client:
        db = app.state.auth.database
        yield client, list(users(db, 4)), db


def create(client, owner, **extras):
    body = {"request_id": str(uuid4()), **extras}
    r = client.post(BASE, headers=owner, json=body)
    assert r.status_code == 200, r.text
    return r.json()["invite"]


def use(client, who, code, confirm=None):
    payload = {"code": code}
    if confirm is not None:
        payload["confirmation"] = confirm
    r = client.post(
        BASE + ("/preview" if confirm is None else "/request"), headers=who, json=payload
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_owner_lifecycle_and_confirmed_relationship(network):
    client, (a, b, c, d), db = network
    assert client.get(BASE + "/current", headers=a).json() == {"invite": None}
    key = str(uuid4())
    card = create(client, a, request_id=key)
    assert create(client, a, request_id=key) == card
    assert client.get(BASE + "/current", headers=a).json() == {"invite": card}
    assert client.get(BASE + "/current", headers=d).json() == {"invite": None}
    code = card["code"]
    assert re.fullmatch(r"[A-HJ-NP-Z2-9]{4}(-[A-HJ-NP-Z2-9]{4}){2}", code)
    assert card["remaining"] == 20 and 604790 < card["expires_at"] - time.time() <= 604800
    with db.connect() as conn:
        assert code not in " ".join(conn.iterdump())
    link = ORIGIN + "/app#network/invite/" + code
    assert use(client, a, code)["status"] == "self"
    assert use(client, a, code, "0" * 64)["status"] == "self"
    preview = use(client, b, link)
    assert preview == {
        "status": "available",
        "viewer": "person1",
        "username": "person0",
        "confirmation": preview["confirmation"],
    }
    assert use(client, b, code.lower().replace("-", " ")) == preview
    assert client.get(CONTACTS, headers=a).json()["received"] == []
    for who, val in ((c, preview["confirmation"]), (b, "f" * 64)):
        r = client.post(BASE + "/request", headers=who, json={"code": code, "confirmation": val})
        assert r.status_code == 409
    sent = use(client, b, code, preview["confirmation"])
    assert sent["status"] == "sent" and sent == use(client, b, link, preview["confirmation"])
    assert client.get(BASE + "/current", headers=a).json()["invite"]["remaining"] == 19
    path = CONTACTS + "/" + sent["contact_id"]
    assert client.post(path + "/accept", headers=d).status_code == 404
    assert client.post(path + "/accept", headers=a).status_code == 204
    assert use(client, b, code)["status"] == "friends"
    for who in (a, b):
        assert client.delete(path + "?pending_only=true", headers=who).status_code == 409
    changed = {**b, "X-Hivelane-Account": d["X-Hivelane-Account"]}
    assert client.delete(path, headers=changed).status_code == 409
    for who in [a, b]:
        [friend] = client.get(CONTACTS, headers=who).json()["contacts"]
        assert not friend["use_for_matching"]
        assert not client.get("/api/account/network", headers=who).json()["visible"]
    assert client.delete(path, headers=b).status_code == 204
    assert use(client, b, code, preview["confirmation"]) == UNAVAILABLE
    assert use(client, b, code) == UNAVAILABLE
    assert client.get(CONTACTS, headers=a).json()["received"] == []


def test_rotation_revocation_expiry_and_replay(network):
    client, (a, b, c, d), db = network
    card = create(client, a)
    path = BASE + "/" + card["id"]
    for actor in (b, c, d):
        assert client.delete(path, headers=actor).status_code == 404
        assert (
            client.post(path + "/share", headers=actor, json={"method": "link"}).status_code == 404
        )
    assert client.post(path + "/share", headers=a, json={"method": "link"}).status_code == 204
    proof = use(client, b, card["code"])["confirmation"]
    new = create(client, a, replace_id=card["id"])
    assert new["id"] != card["id"]
    assert use(client, b, card["code"], proof) == UNAVAILABLE
    assert (
        client.post(
            BASE, headers=a, json={"replace_id": card["id"], "request_id": str(uuid4())}
        ).status_code
        == 409
    )
    token = use(client, b, new["code"])["confirmation"]
    sent = use(client, b, new["code"], token)
    for _ in range(2):
        assert client.delete(BASE + "/" + new["id"], headers=a).status_code == 204
    assert use(client, b, new["code"]) == UNAVAILABLE
    assert (
        client.post(CONTACTS + "/" + sent["contact_id"] + "/accept", headers=a).status_code == 204
    )
    expired = create(client, a)
    with db.connect() as conn:
        conn.execute(
            "UPDATE friend_invites SET created_at=0,expires_at=1 WHERE id=?", (expired["id"],)
        )
    assert use(client, d, expired["code"]) == UNAVAILABLE
    assert client.get(BASE + "/current", headers=a).json() == {"invite": None}
    assert create(client, a)["code"] != expired["code"]


def test_last_slot_and_cross_channel_serialization(network):
    client, (a, b, c, d), db = network
    code = create(client, a)["code"]
    proof = use(client, b, code)["confirmation"]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: use(client, b, code, proof), range(4)))
        assert all(x == results[0] for x in results)
        proof = use(client, c, code)["confirmation"]
        normal = pool.submit(client.post, CONTACTS, headers=c, json={"target": "person0"})
        invited = pool.submit(use, client, c, code, proof)
        assert normal.result().status_code in (204, 409)
        assert invited.result()["status"] == "sent"
    assert len(client.get(CONTACTS, headers=a).json()["received"]) == 2
    left = client.get(BASE + "/current", headers=a).json()["invite"]["remaining"]
    assert left in (18, 19)
    accounts = list(users(db, left, first=4))
    for who in accounts[1:]:
        assert use(client, who, code, use(client, who, code)["confirmation"])["status"] == "sent"
    both = [d, accounts[0]]
    tokens = [use(client, who, code)["confirmation"] for who in both]
    with ThreadPoolExecutor(2) as pool:
        final = list(pool.map(lambda pair: use(client, pair[0], code, pair[1]), zip(both, tokens)))
    assert sorted(r["status"] for r in final) == ["sent", "unavailable"]
    assert client.get(BASE + "/current", headers=a).json()["invite"]["remaining"] == 0
    for who, token, result in zip(both, tokens, final, strict=True):
        assert use(client, who, code, token) == result
    assert len(client.get(CONTACTS, headers=a).json()["received"]) == 2 + left
    with db.connect() as conn:
        assert (
            conn.execute("SELECT count(contact_id) FROM friend_invite_visits").fetchone()[0] == 20
        )


def test_crossed_and_declined_requests(network):
    client, (a, b, c, d), db = network
    card = create(client, a)
    code = card["code"]
    proof = use(client, b, code)["confirmation"]
    assert client.post(CONTACTS, headers=a, json={"target": "person1"}).status_code == 204
    reverse = use(client, b, code, proof)
    assert reverse["status"] == "received"
    assert client.get(CONTACTS, headers=b).json()["contacts"] == []
    assert client.get(BASE + "/current", headers=a).json()["invite"]["remaining"] == 20
    assert client.delete(CONTACTS + "/" + reverse["contact_id"], headers=b).status_code == 204
    assert use(client, b, code, proof) == UNAVAILABLE
    for who, remover in ((c, a), (d, d)):
        confirm = use(client, who, code)["confirmation"]
        sent = use(client, who, code, confirm)
        assert (
            client.delete(CONTACTS + "/" + sent["contact_id"], headers=remover).status_code == 204
        )
        assert use(client, who, code, confirm) == UNAVAILABLE
    assert client.get(BASE + "/current", headers=a).json()["invite"]["remaining"] == 18
    with db.connect() as conn:
        assert sorted(
            row[0]
            for row in conn.execute(
                "SELECT outcome FROM friend_invite_visits WHERE contact_id IS NOT NULL"
            )
        ) == ["declined", "withdrawn"]
    rotated = create(client, a, replace_id=card["id"])
    assert use(client, c, rotated["code"])["status"] == "available"


def test_pending_limit_and_rate_controls(network, monkeypatch):
    client, (a, b, c, d), db = network
    code = create(client, a)["code"]
    token = use(client, b, code)["confirmation"]
    with db.connect() as conn:
        conn.executemany(
            "INSERT INTO contact_requests(id,sender_id,target,created_at) VALUES (?,?,?,0)",
            [(str(i), b["X-Hivelane-Account"], f"p{i}@fixture.invalid") for i in range(50)],
        )
    body = {"code": code, "confirmation": token}
    assert client.post(BASE + "/request", headers=b, json=body).status_code == 422
    assert client.get(BASE + "/current", headers=a).json()["invite"]["remaining"] == 20
    assert not client.get(CONTACTS, headers=a).json()["received"]
    from types import SimpleNamespace

    from hivelane.infrastructure import rate_limits

    frozen = int(time.time()) + 900
    monkeypatch.setattr(rate_limits, "time", SimpleNamespace(time=lambda: frozen))
    for path, who, data, limit in [
        ("", c, {"request_id": "same"}, 12),
        ("/preview", d, {"code": code}, 60),
        ("/request", b, body, 60),
    ]:
        for _ in range(limit):
            assert client.post(BASE + path, headers=who, json=data).status_code in (200, 422)
        assert client.post(BASE + path, headers=who, json=data).status_code == 429


def test_owner_switch_and_revoked_confirmation(network):
    client, (a, b, c, d), db = network
    code = create(client, a)["code"]
    assert client.post(BASE + "/preview", json={"code": code}).status_code == 401
    client.cookies.set("hivelane_session", b["Authorization"].split()[1])
    actual = {**BROWSER, "X-Hivelane-Account": b["X-Hivelane-Account"]}
    wrong = {**BROWSER, "X-Hivelane-Account": c["X-Hivelane-Account"]}
    assert client.get(BASE + "/current", headers=wrong).status_code == 409
    assert client.get(CONTACTS, headers=wrong).status_code == 409
    proof = use(client, actual, code)["confirmation"]
    payload = {"code": code, "confirmation": proof}
    assert client.post(BASE + "/request", headers=wrong, json=payload).status_code == 409
    assert (
        client.post(
            BASE + "/request", headers=actual, json={**payload, "target": "person3"}
        ).status_code
        == 422
    )
    with db.connect() as conn:
        conn.execute("UPDATE accounts SET username='changed' WHERE username='person0'")
    assert client.post(BASE + "/request", headers=actual, json=payload).status_code == 409
    assert not client.get(CONTACTS, headers=actual).json()["sent"]
    assert use(client, actual, code)["username"] == "changed"
    with db.connect() as conn:
        conn.execute("UPDATE accounts SET username='~closed_person0' WHERE username='changed'")
    assert use(client, actual, code) == UNAVAILABLE
    assert use(client, actual, code, proof) == UNAVAILABLE


def test_without_key_and_disabled_invites_leave_ordinary_contacts_intact(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        a, b = list(users(client.app.state.auth.database, 2))
        card = create(client, a)
        assert card["code"] and not card["redisplay"]
        assert client.get(BASE + "/current", headers=a).json()["invite"]["code"] is None
        assert use(client, b, card["code"])["status"] == "available"
    with TestClient(
        create_app(Settings(data_dir=tmp_path, friend_invites_enabled=False))
    ) as client:
        assert client.get(BASE + "/current", headers=a).status_code == 404
        assert (
            client.post(BASE + "/preview", headers=b, json={"code": card["code"]}).status_code
            == 404
        )
        assert client.post(CONTACTS, headers=b, json={"target": "person0"}).status_code == 204
        [row] = client.get(CONTACTS, headers=a).json()["received"]
        assert client.post(CONTACTS + "/" + row["id"] + "/accept", headers=a).status_code == 204


def test_schema_31_upgrade_disabled_and_reopened(tmp_path, monkeypatch):
    from hivelane.db import Database
    from hivelane.infrastructure import migrations

    db = Database(tmp_path / "legacy.sqlite3")
    with monkeypatch.context() as context:
        context.setattr(migrations, "MIGRATIONS", migrations.MIGRATIONS[:31])
        db.initialize()
    a, b = list(users(db, 2))
    with db.connect() as c:
        c.execute(
            """INSERT INTO contact_requests(id,sender_id,recipient_id,target,created_at)
                     VALUES ('legacy',?,?,'person1',0)""",
            (a["X-Hivelane-Account"], b["X-Hivelane-Account"]),
        )
    db.initialize()
    db.initialize()
    with db.connect() as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT id FROM contact_requests").fetchone()[0] == "legacy"
        assert not c.execute("SELECT * FROM friend_invites").fetchall()


def test_creation_race_and_transaction_rollback(network):
    client, (a, b, _, _), db = network
    key = str(uuid4())
    with ThreadPoolExecutor(3) as pool:
        cards = list(pool.map(lambda _: create(client, a, request_id=key), range(3)))
    assert all(card == cards[0] for card in cards)
    code = cards[0]["code"]
    token = use(client, b, code)["confirmation"]
    with db.connect() as c:
        c.execute("""CREATE TRIGGER interrupt_invite BEFORE UPDATE OF contact_id
                     ON friend_invite_visits BEGIN SELECT RAISE(ABORT,'fixture'); END""")
    err = client.post(BASE + "/request", headers=b, json={"code": code, "confirmation": token})
    assert err.status_code >= 500 and code not in err.text
    assert client.get(BASE + "/current", headers=a).json()["invite"]["remaining"] == 20
    assert not client.get(CONTACTS, headers=b).json()["sent"]
    with db.connect() as c:
        c.execute("DROP TRIGGER interrupt_invite")
    assert use(client, b, code, token)["status"] == "sent"
