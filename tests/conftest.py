import pytest
from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.db import Database
from hivelane.main import create_app

INITIAL_PASSWORD = "initial-test-password"
CHANGED_PASSWORD = "changed-test-password"


@pytest.fixture
def web_dir(tmp_path):
    public = tmp_path / "reference-web"
    public.mkdir()
    for page in ("index", "landing", "privacy", "google-callback", "facebook-callback"):
        (public / f"{page}.html").write_text(f"<title>{page}</title>")
    (public / "app.js").write_text("// fixture")
    (public / "style.css").write_text("/* fixture */")
    (public / "brand").mkdir()
    (public / "brand" / "hivelane-lockup-on-light.svg").write_text("<svg/>")
    return public


@pytest.fixture
def pilot(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    application = create_app(settings)
    with TestClient(application) as client:
        people = {}
        for username in ("alice", "bob", "charlie"):
            info = application.state.store.create_account(username, INITIAL_PASSWORD, username)
            login = client.post(
                "/api/auth/login",
                json={
                    "username": username,
                    "password": INITIAL_PASSWORD,
                },
            )
            assert login.status_code == 200
            initial_token = login.json()["access_token"]
            changed = client.post(
                "/api/auth/password",
                headers={
                    "Authorization": f"Bearer {initial_token}",
                },
                json={"current_password": INITIAL_PASSWORD, "new_password": CHANGED_PASSWORD},
            )
            assert changed.status_code == 200
            owner_token = changed.json()["access_token"]
            owner = {"Authorization": f"Bearer {owner_token}"}
            agent_token = client.post("/api/auth/agent-token", headers=owner).json()["access_token"]
            people[username] = {
                **info,
                "owner": owner,
                "agent": {"Authorization": f"Bearer {agent_token}"},
                "initial_token": initial_token,
            }
        yield client, people, Database(settings.database_path)


def start_conversation(client, people, key="test-request", text="23*17"):
    response = client.post(
        "/api/conversations",
        headers=people["alice"]["agent"],
        json={
            "recipient_agent_id": people["bob"]["agent_id"],
            "subject": key,
            "initial_message": text,
            "client_request_id": key,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["conversation"]["id"]
