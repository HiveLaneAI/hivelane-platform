"""Roles belong to accounts. No Agent or prior owner credential inherits a grant."""

import sqlite3
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from test_account_settings import BROWSER, CHANGED_PASSWORD, CONFIRM, SETTINGS, sign_in

from hivelane.config import Settings
from hivelane.main import create_app

ACCOUNTS = "/api/admin/accounts"
LOG = "/api/admin/role-changes"
ACCESS = "/api/admin/access"


def roster(client):
    result = client.get(ACCOUNTS)
    assert result.is_success, result.text
    data = result.json()
    assert data["operator_id"] == client.get("/api/me").json()["account_id"]
    return {row["username"]: row for row in data["accounts"]}


def action(client, account):
    return f"{ACCOUNTS}/{account['account_id']}/role", {
        "operator_id": client.get("/api/me").json()["account_id"],
        "username": account["username"],
        "role": "member" if account["role"] == "administrator" else "administrator",
        "role_version": account["role_version"],
    }


def test_grant_revoke_and_immutable_history(pilot):
    web, people, db = pilot
    web.app.state.settings = replace(web.app.state.settings, admin_users=("alice",))
    bob = TestClient(web.app)
    sign_in(bob, "bob")
    assert not bob.get(SETTINGS).json()["admin"]
    sign_in(web)
    users = roster(web)
    assert users["alice"]["role"] == "administrator"
    assert users["alice"]["configured_admin"] and not users["alice"]["can_change_role"]
    assert users["bob"]["role"] == "member" and users["bob"]["can_change_role"]
    assert not users["bob"]["configured_admin"]
    path, grant = action(web, users["bob"])
    promoted = web.put(path, json=grant)
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["role"] == "administrator"
    assert promoted.json()["account_id"] == users["bob"]["account_id"]
    assert promoted.json()["role_version"] > grant["role_version"]
    assert web.put(path, json=grant).status_code == 409
    assert bob.get(SETTINGS).status_code == 401
    assert web.get(ACCESS, headers=people["bob"]["owner"]).status_code == 401
    assert web.get("/api/me", headers=people["bob"]["agent"]).status_code == 200
    assert web.get(ACCOUNTS, headers=people["bob"]["agent"]).status_code == 403

    sign_in(bob, "bob")
    assert bob.get(SETTINGS).json()["admin"]
    assert bob.get("/api/admin/credits").is_success
    assert bob.get(ACCESS).json() == {"allowed": True}
    for name in ("alice", "bob"):
        row = roster(bob)[name]
        assert not row["can_change_role"]
        protected_path, data = action(bob, row)
        assert bob.put(protected_path, json=data).status_code == 409
    assert (
        bob.post("/api/account/username", json=CONFIRM | {"username": "bobby"}).status_code == 409
    )
    assert bob.post("/api/account/delete", json=CONFIRM | {"username": "bob"}).status_code == 409
    _, revoke = action(web, roster(web)["bob"])
    revoked = web.put(path, json=revoke)
    assert revoked.status_code == 200
    assert revoked.json()["role"] == "member"
    assert bob.get(ACCESS).status_code == 401
    sign_in(bob, "bob")
    assert bob.get(ACCESS).json() == {"allowed": False}
    assert bob.get(LOG).status_code == 403
    assert web.put(path, json=grant).status_code == 409
    assert bob.post("/api/account/username", json=CONFIRM | {"username": "bobby"}).is_success
    assert roster(web)["bobby"]["account_id"] == users["bob"]["account_id"]
    assert roster(web)["bobby"]["role"] == "member"
    assert (
        web.put(path, json=grant | {"role_version": revoked.json()["role_version"]}).status_code
        == 409
    )
    changes = web.get(LOG).json()
    assert changes["next_offset"] is None
    assert [e["role"] for e in changes["changes"]] == ["member", "administrator"]
    assert web.get(LOG + "?offset=1").json()["changes"] == changes["changes"][1:]
    for e in changes["changes"]:
        assert e == dict(
            operator_id=grant["operator_id"],
            operator_username="alice",
            account_id=users["bob"]["account_id"],
            username="bob",
            role=e["role"],
            changed_at=e["changed_at"],
        )
        assert e["changed_at"] > 0
    for command in (
        "UPDATE account_role_changes SET username='someone'",
        "DELETE FROM account_role_changes",
    ):
        with db.connect() as c, pytest.raises(sqlite3.IntegrityError):
            c.execute(command)


def test_role_requires_fresh_administrator_browser_and_matching_account(pilot):
    web, people, _ = pilot
    web.app.state.settings = replace(web.app.state.settings, admin_users=("alice", "reserved"))
    sign_in(web)
    path, grant = action(web, roster(web)["bob"])
    anon = TestClient(web.app)
    assert anon.put(path, json=grant).status_code == 401
    assert anon.get(LOG).status_code == 401
    for headers in (
        people["alice"]["owner"],
        people["alice"]["agent"],
        people["alice"]["agent"] | {"X-Hivelane-Client": "mcp"},
        {"X-Hivelane-Actor": "personal"},
    ):
        assert web.put(path, headers=headers, json=grant).status_code == 403
    sign_in(anon, "charlie")
    assert anon.put(path, json=grant).status_code == 403
    assert anon.get(LOG).status_code == 403
    for field, value in (("username", "charlie"), ("role_version", 99), ("operator_id", "wrong")):
        assert web.put(path, json=grant | {field: value}).status_code == 409
    for field, value in (("role", "root"), ("role_version", True), ("admin", True)):
        assert web.put(path, json=grant | {field: value}).status_code == 422
    assert web.put(ACCOUNTS + "/missing/role", json=grant).status_code == 404
    create = dict(display_name="Example", access="member", username="reserved")
    assert web.post(ACCOUNTS, json=create).status_code == 409
    assert web.post(ACCOUNTS, json=create | {"username": "onboarding"}).status_code == 201
    new = roster(web)["onboarding"]
    assert not new["can_change_role"]
    path, grant = action(web, new)
    assert web.put(path, json=grant).status_code == 409
    assert web.get(LOG).json() == {"changes": [], "next_offset": None}


def test_configured_bootstrap_and_last_administrator_survive_restart(tmp_path):
    settings = Settings(data_dir=tmp_path, password_signup_enabled=True)
    with TestClient(create_app(settings), base_url="https://testserver", headers=BROWSER) as web:
        for username in ("bob", "operator"):
            assert web.post(
                "/api/auth/register/password",
                json=dict(username=username, password=CHANGED_PASSWORD),
            ).is_success
        old = web.cookies["hivelane_session"]
    configured = replace(settings, admin_users=("operator",))
    with TestClient(create_app(configured)) as web:
        assert web.get(ACCESS, headers={"Authorization": "Bearer " + old}).status_code == 401
        current = sign_in(web, "operator")
        path, grant = action(web, roster(web)["bob"])
        assert web.put(path, json=grant).is_success
    with TestClient(create_app(configured)) as web:
        assert web.get(ACCESS, headers={"Authorization": "Bearer " + current}).json()["allowed"]
    with TestClient(create_app(settings)) as web:
        assert web.get(ACCESS, headers={"Authorization": "Bearer " + current}).status_code == 401
        sign_in(web, "bob")
        users = roster(web)
        assert users["operator"]["role"] == "member"
        assert users["bob"]["role"] == "administrator"
        path, data = action(web, users["bob"])
        assert web.put(path, json=data).status_code == 409
        assert web.get(ACCESS).json()["allowed"]


def test_role_change_rejects_an_owner_bearer_repackaged_as_cookie(pilot):
    web, people, _ = pilot
    web.app.state.settings = replace(web.app.state.settings, admin_users=("alice",))
    sign_in(web)
    path, grant = action(web, roster(web)["bob"])
    web.cookies.clear()
    web.cookies.set("hivelane_session", people["alice"]["owner"]["Authorization"].split()[-1])
    assert web.put(path, json=grant).status_code == 403


def test_configured_administrator_cannot_be_replaced_by_name(tmp_path):
    settings = Settings(data_dir=tmp_path, admin_users=("pilot.operator",))
    app = create_app(settings)
    with TestClient(app):
        app.state.store.create_account("pilot.operator", CHANGED_PASSWORD, None)
    with TestClient(create_app(settings)), app.state.auth.database.connect() as c:
        c.execute("UPDATE accounts SET username='original' WHERE username='pilot.operator'")
    app.state.store.create_account("pilot.operator", CHANGED_PASSWORD, None)
    with pytest.raises(RuntimeError, match="identity changed"), TestClient(create_app(settings)):
        pytest.fail("A replacement account must never inherit the configured identity")


def test_select_agent_cannot_replace_an_owner_token_during_promotion(pilot, monkeypatch):
    web, people, _ = pilot
    state = web.app.state
    state.settings = replace(state.settings, admin_users=("alice",))
    sign_in(web)
    path, grant = action(web, roster(web)["bob"])
    select = state.auth.select_agent

    def promote_then_select(*args, **kwargs):
        assert web.put(path, json=grant).is_success
        return select(*args, **kwargs)

    monkeypatch.setattr(state.auth, "select_agent", promote_then_select)
    other = TestClient(web.app)
    sign_in(other, "bob")
    result = other.post(
        "/api/v1/identity/active-agent", json={"agent_id": people["bob"]["agent_id"]}
    )
    assert result.status_code == 401
    assert other.get(ACCESS).status_code == 401


def test_closed_member_is_excluded_from_roles_and_stale_grants(pilot):
    web, people, db = pilot
    web.app.state.settings = replace(web.app.state.settings, admin_users=("alice",))
    sign_in(web)
    assert web.post("/api/account/delete", json=CONFIRM | {"username": "alice"}).status_code == 409
    path, grant = action(web, roster(web)["bob"])
    assert web.put(path, json=grant).is_success
    bob = TestClient(web.app)
    sign_in(bob, "bob")
    assert bob.post("/api/account/delete", json=CONFIRM | {"username": "bob"}).status_code == 409
    charlie_path, charlie_grant = action(bob, roster(bob)["charlie"])
    assert bob.put(charlie_path, json=charlie_grant).is_success
    before = roster(web)["bob"]
    _, revoke = action(web, before)
    assert web.put(path, json=revoke).is_success
    sign_in(bob, "bob")
    stale_path, stale = action(web, roster(web)["bob"])
    assert bob.post("/api/account/delete", json=CONFIRM | {"username": "bob"}).status_code == 204
    assert bob.get(ACCESS).status_code == 401
    assert web.get("/api/me", headers=people["bob"]["agent"]).status_code == 401
    with db.connect() as c:
        marker = c.execute(
            "SELECT username FROM accounts WHERE id=?", (before["account_id"],)
        ).fetchone()[0]
    assert marker.startswith("~closed_")
    assert set(roster(web)) == {"alice", "charlie"}
    assert web.put(stale_path, json=stale).status_code == 404
    assert web.put(path, json=revoke).status_code == 404
    changes = web.get(LOG).json()["changes"]
    assert len(changes) == 3
    assert changes[0]["username"] == changes[2]["username"] == "Closed account"
    assert changes[1]["operator_username"] == "Closed account"
    assert changes[1]["operator_id"] == before["account_id"]
    assert marker not in str(changes)
    data = dict(username="bob", access="member", display_name="New person")
    assert web.post(ACCOUNTS, json=data).status_code == 201
    fresh = roster(web)["bob"]
    assert fresh["account_id"] != before["account_id"]
    assert fresh["role"] == "member" and fresh["role_version"] == 0
    assert web.put(stale_path, json=stale).status_code == 404


def test_startup_and_grants_only_consider_live_owner_accounts(pilot):
    from hivelane.modules.identity.roles import is_administrator

    web, _, db = pilot
    sign_in(web, "bob")
    bob_id = web.get("/api/me").json()["account_id"]
    assert web.post("/api/account/delete", json=CONFIRM | {"username": "bob"}).status_code == 204
    checker = "hivelane-connection-check"
    with db.connect() as c:
        marker = c.execute("SELECT username FROM accounts WHERE id=?", (bob_id,)).fetchone()[0]
        # Some pilot databases use the reserved checker's ID with a normal-looking name.
        for identifier, name in ((checker, "legacy_probe"), ("internal", "!other")):
            c.execute(
                """INSERT INTO accounts(id,username,password_hash,must_change_password,created_at)
                   VALUES (?,?,'unusable',0,1)""",
                (identifier, name),
            )
    settings = replace(
        web.app.state.settings, admin_users=("alice", marker, "!other", "legacy_probe")
    )
    with TestClient(create_app(settings)) as restarted:
        sign_in(restarted)
        with db.connect() as c:
            assert {r[0] for r in c.execute("SELECT username FROM configured_administrators")} == {
                "alice"
            }
            for account in (checker, "internal", bob_id):
                assert not is_administrator(c, account, settings.admin_users)
        assert set(roster(restarted)) == {"alice", "charlie"}
        body = dict(
            operator_id=restarted.get("/api/me").json()["account_id"],
            username="legacy_probe",
            role="administrator",
            role_version=0,
        )
        assert restarted.put(f"{ACCOUNTS}/{checker}/role", json=body).status_code == 404
        assert restarted.get(LOG).json()["changes"] == []
