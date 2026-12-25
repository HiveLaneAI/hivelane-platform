import time

import pytest
from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.main import create_app

BROWSER = {"X-Hivelane-Client": "browser"}


@pytest.fixture
def onboarding(tmp_path):
    app = create_app(
        Settings(
            data_dir=tmp_path,
            smtp_host="fixture.invalid",
            smtp_from="dev@fixture.invalid",
            email_auth_secret="synthetic-only-email-authentication-test-secret",
            admin_users=("operator",),
        )
    )
    mail = {}
    app.state.email_access.send_code = lambda email, code: mail.update({email: code})
    with TestClient(app, base_url="https://hivelane.test", headers=BROWSER) as client:
        yield client, mail


def verify_email(client, mail, email, purpose):
    start = client.post("/api/auth/email/start", json={"email": email, "purpose": purpose})
    assert start.status_code == 200, start.text
    challenge = {"challenge_id": start.json()["challenge_id"]}
    incorrect = "123456" if mail[email] != "123456" else "000000"
    wrong = client.post("/api/auth/email/verify", json={**challenge, "code": incorrect})
    assert wrong.status_code == 400
    result = client.post("/api/auth/email/verify", json={**challenge, "code": mail[email]})
    assert result.status_code == 200, result.text
    assert (
        client.post("/api/auth/email/verify", json={**challenge, "code": mail[email]}).status_code
        == 400
    )
    return result


def register(client, mail, username):
    email = f"{username}@fixture.invalid"
    verification = verify_email(client, mail, email, "register")
    details = {**verification.json(), "username": username, "display_name": username.title()}
    forbidden = client.post("/api/auth/register", json={**details, "username": "operator"})
    assert forbidden.status_code == 409
    created = client.post("/api/auth/register", json=details)
    assert created.status_code == 201, created.text
    assert "access_token" not in created.json()
    assert "HttpOnly" in created.headers["set-cookie"]
    assert client.post("/api/auth/register", json=details).status_code == 400
    wallet = client.get("/api/v1/hosted/workspace").json()["wallet"]
    assert wallet["available"] == 100 and len(wallet["activity"]) == 1
    return client.get("/api/me").json()


def test_private_inbox_and_accepted_contact_across_registrations(onboarding):
    client, mail = onboarding
    alice = register(client, mail, "alice")
    assert client.get("/api/agents").json() == {"agents": []}
    assert client.get("/api/admin/access").json() == {"allowed": False}
    assert client.get("/api/admin/accounts").status_code == 403
    assert (
        client.post(
            "/api/account/links", json={"title": "Portfolio", "url": "https://example.com"}
        ).status_code
        == 204
    )
    assert (
        client.post("/api/account/contacts", json={"target": "bob@fixture.invalid"}).status_code
        == 204
    )
    pending = client.get("/api/account/contacts").json()["sent"][0]
    assert client.post(f"/api/account/contacts/{pending['id']}/accept").status_code == 404
    service = {"name": "Test", "description": "Synthetic", "tags": [], "active": True}
    assert client.post("/api/v1/services", json=service).status_code == 409
    draft = client.post("/api/v1/services", json={**service, "active": False})
    assert draft.status_code == 200

    assert client.delete("/api/auth/session").status_code == 204
    register(client, mail, "other")
    assert client.get("/api/account/contacts").json()["received"] == []
    assert client.post(f"/api/account/contacts/{pending['id']}/accept").status_code == 404
    assert client.delete("/api/auth/session").status_code == 204
    bob = register(client, mail, "bob")
    assert bob["agent_id"] != alice["agent_id"]
    assert client.get("/api/v1/services").json()["services"] == []
    inbox = client.get("/api/account/contacts").json()["received"]
    assert inbox == [{"id": pending["id"], "username": "alice", "display_name": "Alice"}]
    assert client.get("/api/account/profile").json()["links"] == []
    assert client.post(f"/api/account/contacts/{pending['id']}/accept").status_code == 204
    assert (
        client.put(
            f"/api/account/contacts/{pending['id']}", json={"use_for_matching": True}
        ).status_code
        == 204
    )
    assert client.get("/api/account/contacts").json()["contacts"][0]["use_for_matching"]

    assert client.delete("/api/auth/session").status_code == 204
    # Reset the synthetic clock data so the sign-in can start within the cooldown.
    with client.app.state.catalog.database.connect() as connection:
        connection.execute("UPDATE email_challenges SET created_at=?", (time.time() - 60,))
    result = verify_email(client, mail, "alice@fixture.invalid", "login")
    assert result.json()["authenticated"]
    assert client.get("/api/me").json() == alice
    assert client.get("/api/account/profile").json()["links"][0]["title"] == "Portfolio"
    assert not client.get("/api/account/contacts").json()["contacts"][0]["use_for_matching"]


def test_admin_can_manage_indexer_access_and_provision_pilot_accounts(onboarding):
    client, _ = onboarding
    app = client.app
    path = "/api/admin/indexers"
    host = "indexer.example.org"
    assert client.post(path, json={"hostname": host}).status_code == 401
    app.state.store.create_account("operator", "test-admin-initial-password", None)
    assert (
        client.post(
            "/api/auth/login",
            json={
                "username": "operator",
                "password": "test-admin-initial-password",
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/auth/password",
            json={
                "current_password": "test-admin-initial-password",
                "new_password": "test-admin-changed-password",
            },
        ).status_code
        == 200
    )
    assert client.post(path, json={"hostname": "127.0.0.1"}).status_code == 422
    assert client.post(path, json={"hostname": host}).status_code == 204
    assert client.get(path).json() == {"allowed_hosts": [host]}

    def add_version():
        return client.post(
            f"/api/v1/indexers/{engine}/versions",
            json={
                "version": "1.0.0",
                "endpoint": f"https://{host}/match",
                "capabilities": ["services"],
            },
        )

    engine = client.post(
        "/api/v1/indexers",
        json={
            "name": "Synthetic Indexer",
            "description": "Indexer approval test",
        },
    ).json()["id"]
    # The runtime uses the same allowlist. Creating a draft does not call the host.
    assert add_version().status_code == 200
    assert client.delete(f"{path}/{host}").status_code == 204
    assert client.get(path).json() == {"allowed_hosts": []}
    assert add_version().status_code == 422

    accounts = "/api/admin/accounts"
    provisioned = {"username": "indexer_new", "display_name": "Provider", "access": "indexer"}
    created = client.post(accounts, json=provisioned)
    assert created.status_code == 201, created.text
    assert created.json()["agent_id"] is None
    private_password = created.json()["initial_password"]
    assert client.post(accounts, json=provisioned).status_code == 409
    assert private_password not in client.get(accounts).text
    assert client.delete("/api/auth/session").status_code == 204
    assert client.post(
        "/api/auth/login",
        json={
            "username": provisioned["username"],
            "password": private_password,
        },
    ).json()["must_change_password"]


def test_password_signup_and_return_without_email_or_google(tmp_path):
    path = "/api/auth/register/password"
    payload = {"username": "new_member", "password": "synthetic-passphrase"}
    settings = Settings(data_dir=tmp_path, password_signup_enabled=True, admin_users=("operator",))
    with TestClient(create_app(settings), base_url="https://hivelane.test") as client:
        assert client.get(path).json() == {"enabled": True}
        assert not client.get("/api/auth/email").json()["enabled"]
        assert client.post(path, json=payload).status_code == 403
        client.headers.update(BROWSER)
        assert client.post(path, json={**payload, "password": "short"}).status_code == 422
        assert client.post(path, json={**payload, "username": "operator"}).status_code == 409
        created = client.post(path, json=payload)
        assert created.status_code == 201 and "access_token" not in created.json()
        assert "HttpOnly" in created.headers["set-cookie"]
        owner = client.get("/api/me").json()
        assert owner["username"] == payload["username"] and not owner["must_change_password"]
        with client.app.state.auth.database.connect() as connection:
            row = connection.execute(
                "SELECT email FROM account_profiles WHERE account_id=?", (owner["account_id"],)
            ).fetchone()
            assert row["email"] is None
        assert client.get("/api/admin/access").json() == {"allowed": False}
        assert client.get("/api/agents").json() == {"agents": []}
        assert client.delete("/api/auth/session").status_code == 204
        assert client.get("/api/me").status_code == 401
        assert (
            client.post(path, json={**payload, "password": "different-passphrase"}).status_code
            == 409
        )
        assert client.post("/api/auth/login", json=payload).is_success
        assert client.get("/api/me").json() == owner
        with client.app.state.auth.database.connect() as c:
            assert [
                tuple(r)
                for r in c.execute("SELECT account_id,kind,method FROM login_event ORDER BY rowid")
            ] == [
                (owner["account_id"], "registration_session", "password"),
                (owner["account_id"], "login", "password"),
            ]


def test_password_signup_is_opt_in_and_rate_limited(tmp_path):
    path = "/api/auth/register/password"
    payload = {"username": "reserved", "password": "synthetic-passphrase"}
    with TestClient(create_app(Settings(data_dir=tmp_path)), headers=BROWSER) as client:
        assert client.get(path).json() == {"enabled": False}
        assert client.post(path, json=payload).status_code == 403
    settings = Settings(data_dir=tmp_path, password_signup_enabled=True, admin_users=("reserved",))
    with TestClient(create_app(settings), headers=BROWSER) as client:
        for _ in range(10):
            assert client.post(path, json=payload).status_code == 409
        assert client.post(path, json={**payload, "username": "new_member"}).status_code == 429
