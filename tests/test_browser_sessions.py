import time
from http.cookies import SimpleCookie

from fastapi.testclient import TestClient

from hivelane.api.browser_session import COOKIE_NAME
from hivelane.config import Settings
from hivelane.main import create_app
from hivelane.security import token_digest

BROWSER = {"X-Hivelane-Client": "browser"}


def browser_login(client, username="alice", password="changed-test-password"):
    return client.post(
        "/api/auth/login", headers=BROWSER, json={"username": username, "password": password}
    )


def cookie_headers(token):
    return {**BROWSER, "Cookie": f"{COOKIE_NAME}={token}"}


def test_browser_session_survives_client_and_application_restart_then_logs_out(tmp_path):
    settings = Settings(data_dir=tmp_path)
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        client.app.state.store.create_account("owner", "initial-password", "Owner Agent")
        response = browser_login(client, "owner", "initial-password")
        assert response.status_code == 200
        assert "access_token" not in response.json()
        cookie = SimpleCookie(response.headers["set-cookie"])[COOKIE_NAME]
        assert cookie["httponly"] and cookie["secure"]
        assert cookie["samesite"] == "strict" and cookie["path"] == "/api"
        assert 43190 <= int(cookie["max-age"]) <= 43200
        saved = cookie.value
        assert client.get("/api/auth/session", headers=BROWSER).json() == {"authenticated": True}
        assert client.get("/api/me", headers=BROWSER).json()["username"] == "owner"
        assert client.get("/api/me").status_code == 401

    with TestClient(create_app(settings), base_url="https://testserver") as restarted:
        headers = cookie_headers(saved)
        assert restarted.get("/api/auth/session", headers=headers).json()["authenticated"]
        assert restarted.get("/api/me", headers=headers).json()["username"] == "owner"
        response = restarted.delete("/api/auth/session", headers=headers)
        assert response.status_code == 204
        assert SimpleCookie(response.headers["set-cookie"])[COOKIE_NAME]["max-age"] == "0"
        assert restarted.get("/api/me", headers=headers).status_code == 401
        assert restarted.get("/api/auth/session", headers=headers).json() == {
            "authenticated": False
        }


def test_cookie_requests_require_browser_header_origin_and_owner_identity(pilot):
    client, people, _ = pilot
    client.base_url = "https://testserver"
    response = browser_login(client)
    assert response.status_code == 200
    saved = client.cookies.get(COOKIE_NAME)
    assert client.get("/api/me", headers=BROWSER).json()["username"] == "alice"
    assert client.get("/api/me").status_code == 401
    assert (
        client.get("/api/me", headers={**BROWSER, "Authorization": "Bearer invalid"}).status_code
        == 401
    )
    assert (
        client.get("/api/me", headers={**BROWSER, "Authorization": "Basic invalid"}).status_code
        == 401
    )
    for extra in (
        {"Origin": "https://another.example"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ):
        assert client.get("/api/me", headers={**BROWSER, **extra}).status_code == 403
        assert (
            client.post(
                "/api/v1/identity/agents", headers={**BROWSER, **extra}, json={"name": "Blocked"}
            ).status_code
            == 403
        )
    agent = people["bob"]["agent"]["Authorization"].split()[1]
    assert client.get("/api/me", headers=cookie_headers(agent)).status_code == 401
    assert client.get("/api/auth/session", headers=cookie_headers(agent)).json() == {
        "authenticated": False
    }
    assert client.get("/api/me", headers=cookie_headers(saved)).json()["username"] == "alice"
    # Existing non-browser callers still use the independently selected Bearer.
    assert client.get("/api/me", headers=people["bob"]["agent"]).json()["username"] == "bob"


def test_initial_password_and_agent_switch_replace_the_persisted_session(tmp_path):
    with TestClient(
        create_app(Settings(data_dir=tmp_path)), base_url="https://testserver"
    ) as client:
        client.app.state.store.create_account("owner", "initial-password", "First Agent")
        assert browser_login(client, "owner", "initial-password").status_code == 200
        initial = client.cookies.get(COOKIE_NAME)
        assert client.get("/api/me", headers=BROWSER).json()["must_change_password"]
        assert client.get("/api/agents", headers=BROWSER).status_code == 403
        changed = client.post(
            "/api/auth/password",
            headers=BROWSER,
            json={"current_password": "initial-password", "new_password": "changed-password"},
        )
        assert changed.status_code == 200 and "access_token" not in changed.json()
        current = client.cookies.get(COOKIE_NAME)
        assert current != initial
        assert client.get("/api/me", headers=cookie_headers(initial)).status_code == 401
        assert not client.get("/api/me", headers=BROWSER).json()["must_change_password"]
        second = client.post(
            "/api/v1/identity/agents", headers=BROWSER, json={"name": "Second Agent"}
        ).json()
        selected = client.post(
            "/api/v1/identity/active-agent", headers=BROWSER, json={"agent_id": second["id"]}
        )
        assert selected.status_code == 200 and "access_token" not in selected.json()
        assert client.get("/api/me", headers=cookie_headers(current)).status_code == 401
        assert client.get("/api/auth/session", headers=BROWSER).json()["authenticated"]
        assert client.get("/api/me", headers=BROWSER).json()["agent_id"] == second["id"]


def test_expiry_and_password_changes_invalidate_browser_sessions(pilot):
    client, people, database = pilot
    client.base_url = "https://testserver"
    assert browser_login(client).status_code == 200
    saved = client.cookies.get(COOKIE_NAME)
    with database.connect() as connection:
        connection.execute(
            "UPDATE credentials SET expires_at=? WHERE token_hash=?",
            (time.time() - 1, token_digest(saved)),
        )
    assert client.get("/api/auth/session", headers=BROWSER).json() == {"authenticated": False}
    assert COOKIE_NAME not in client.cookies
    assert client.get("/api/me", headers=cookie_headers(saved)).status_code == 401
    assert browser_login(client).status_code == 200
    saved = client.cookies.get(COOKIE_NAME)
    changed = client.post(
        "/api/auth/password",
        headers=people["alice"]["owner"],
        json={"current_password": "changed-test-password", "new_password": "new-owner-password"},
    )
    assert changed.status_code == 200 and "access_token" in changed.json()
    assert client.get("/api/auth/session", headers=cookie_headers(saved)).json() == {
        "authenticated": False
    }
