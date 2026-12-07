import time

from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.main import create_app


def test_initial_password_gate_and_owner_agent_credential_separation(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        client.app.state.store.create_account("owner", "initial-password", "Owner Agent")
        login = client.post(
            "/api/auth/login",
            json={
                "username": "owner",
                "password": "initial-password",
            },
        ).json()
        old = {"Authorization": f"Bearer {login['access_token']}"}
        assert client.get("/api/me", headers=old).json()["must_change_password"]
        assert client.get("/api/agents", headers=old).status_code == 403
        assert client.post("/api/auth/agent-token", headers=old).status_code == 403
        changed = client.post(
            "/api/auth/password",
            headers=old,
            json={
                "current_password": "initial-password",
                "new_password": "changed-password",
            },
        ).json()
        owner = {"Authorization": f"Bearer {changed['access_token']}"}
        assert client.get("/api/me", headers=old).status_code == 401
        token = client.post("/api/auth/agent-token", headers=owner).json()["access_token"]
        agent = {"Authorization": f"Bearer {token}"}
        assert client.post("/api/auth/agent-token", headers=agent).status_code == 403
        assert (
            client.post(
                "/api/auth/password",
                headers=agent,
                json={
                    "current_password": "changed-password",
                    "new_password": "next-password",
                },
            ).status_code
            == 403
        )
        client.post("/api/auth/agent-token", headers=owner)
        assert client.get("/api/me", headers=agent).status_code == 401
        assert client.delete("/api/auth/session", headers=owner).status_code == 204
        assert client.get("/api/me", headers=owner).status_code == 401


def test_login_failure_limits_are_persistent_and_passwords_are_not_echoed(tmp_path):
    settings = Settings(data_dir=tmp_path)
    with TestClient(create_app(settings)) as client:
        for _ in range(5):
            assert (
                client.post(
                    "/api/auth/login",
                    json={
                        "username": "unknown",
                        "password": "incorrect",
                    },
                ).status_code
                == 401
            )
    with TestClient(create_app(settings)) as restarted:
        assert (
            restarted.post(
                "/api/auth/login",
                json={
                    "username": "unknown",
                    "password": "incorrect",
                },
            ).status_code
            == 429
        )
        secret = "sensitive-do-not-echo" * 20
        response = restarted.post("/api/auth/login", json={"username": "owner", "password": secret})
        assert response.status_code == 422 and secret not in response.text


def test_credentials_are_hashed_expire_and_cards_expose_no_account_secrets(pilot):
    client, people, database = pilot
    response = client.put(
        "/api/agents/me",
        headers=people["alice"]["agent"],
        json={
            "name": "Alice",
            "expertise": "Mathematics",
            "tags": ["math", "math"],
            "sources": ["https://example.com/profile"],
        },
    )
    assert response.status_code == 200 and response.json()["tags"] == ["math"]
    cards = client.get("/api/agents", headers=people["bob"]["owner"]).json()["agents"]
    assert (
        client.get("/api/me", headers=people["bob"]["owner"]).json()["must_change_password"]
        is False
    )
    assert len(cards) == 3
    assert not ({"account_id", "password_hash", "token_hash"} & set(cards[0]))
    raw_token = people["alice"]["agent"]["Authorization"].split()[1]
    with database.connect() as connection:
        credentials = [dict(row) for row in connection.execute("SELECT * FROM credentials")]
        assert raw_token not in str(credentials)
        connection.execute("UPDATE credentials SET expires_at=?", (time.time() - 1,))
    assert client.get("/api/me", headers=people["alice"]["agent"]).status_code == 401


def test_body_limit_and_cross_origin_rejection(pilot):
    client, people, _ = pilot
    assert client.post("/api/auth/login", content=b"x" * 65537).status_code == 413
    assert (
        client.get(
            "/api/me",
            headers={
                **people["alice"]["owner"],
                "Origin": "https://another.example",
            },
        ).status_code
        == 403
    )
