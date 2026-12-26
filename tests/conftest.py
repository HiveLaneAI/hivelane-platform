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


def start_conversation(client, people, key="test-request", text="23*17", *, service_id=None):
    response = client.post(
        "/api/conversations",
        headers=people["alice"]["agent"],
        json={
            "service_id": service_id,
            "recipient_agent_id": people["bob"]["agent_id"],
            "subject": key,
            "initial_message": text,
            "client_request_id": key,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["conversation"]["id"]


def publish_job(client, person):
    r = client.post(
        "/api/v1/services",
        headers=person["owner"],
        json={
            "name": "Calculation",
            "description": "Calculate numbers",
            "tags": ["math"],
        },
    )
    r.raise_for_status()
    return r.json()["id"]


def start_job(client, people, key="test-request"):
    return start_conversation(client, people, key, service_id=publish_job(client, people["bob"]))


def drop_hosted_order_extensions(c):
    c.execute("DROP TABLE reply_receivers")
    c.execute("DROP TABLE login_event")
    c.execute("DELETE FROM schema_metadata WHERE key='login_events_since'")
    c.execute("DROP TRIGGER replace_hosted_notice")
    c.execute("DROP TRIGGER remove_hosted_notice")
    c.execute("DROP TRIGGER remove_request_route")
    c.execute("DROP TABLE hosted_attempts")
    c.execute("DROP TABLE hosted_busy")
    c.execute("DROP INDEX active_recipient")
    c.execute("DROP TRIGGER notify_revoked_buyer")
    c.execute("DROP TABLE hosted_decisions")
    c.execute("DROP INDEX oauth_limit_expiry")
    c.execute("DROP VIEW creem_receipts")
    c.execute("DROP TRIGGER protect_reviewed_checkout_INSERT")
    c.execute("DROP TRIGGER protect_reviewed_checkout_UPDATE")
    c.execute("DROP TABLE creem_payment_review")
    c.execute("DROP TABLE creem_creation")
    for trigger in (
        "revoke_hosted_route",
        "retire_hosted_route",
        "stop_hosted_route",
        "close_hosted_route",
        "approved_hosted_event",
        "reply_hosted_event",
    ):
        c.execute("DROP TRIGGER " + trigger)
    c.execute("DROP TABLE mcp_hosted_routes")
    c.execute("DROP TABLE hosted_budgets")


def restore_pre_service_schema(c):
    drop_hosted_order_extensions(c)
    c.execute("DROP TRIGGER revoke_hosted_requests")
    c.execute("DROP TABLE hosted_requests")
    c.execute("DROP TRIGGER remember_job_receiver")
    c.execute("DROP TABLE worker_receivers")
    c.execute("DROP INDEX worker_route_activity")
    c.execute("DROP INDEX worker_attempt")
    c.execute("DROP TABLE friend_invite_shares")
    c.execute("DROP TABLE friend_invite_visits")
    c.execute("DROP TABLE friend_invites")
    c.execute("DROP TABLE specialist_reviews")
    c.execute("DROP TABLE specialist_runtime")
    c.execute("DROP TABLE billing_events")
    c.execute("DROP TABLE billing_checkouts")
    c.execute("DROP VIEW credit_postings")
    c.execute("DROP TABLE creem_reversals")
    c.execute("DROP TABLE creem_refunds")
    c.execute("DROP TABLE creem_checkouts")
    c.execute("DROP TABLE credit_deposits")
    for table in ("credit_grants", "credit_turns", "credit_policies"):
        c.execute("DROP TABLE " + table)
    c.execute("ALTER TABLE messages DROP COLUMN reply_kind")
    for table in (
        "hosted_reviews",
        "hosted_commands",
        "hosted_messages",
        "hosted_updates",
        "hosted_holds",
        "hosted_tasks",
        "hosted_skills",
    ):
        c.execute("DROP TABLE " + table)
    c.execute("DROP INDEX hosted_credit_account")
    c.execute("DROP TRIGGER revoke_worker_events")
    c.execute("DROP TRIGGER retire_worker_events")
    c.execute("DROP TABLE mcp_worker_routes")
    c.execute("DROP TABLE mcp_worker_stops")
    c.execute("DROP TRIGGER revoke_event_target")
    c.execute("DROP TRIGGER withdraw_event_target")
    c.execute("DROP TABLE mcp_reply_routes")
    for table in ("service_jobs", "service_rules", "paused_agents", "web_identities"):
        c.execute(f"DROP TABLE {table}")
    c.execute("DROP TABLE browser_sessions")
    c.execute("DROP TABLE account_preferences")
    c.execute("DROP TRIGGER retire_service_threads")
    c.execute("DROP INDEX service_threads")
    c.execute("ALTER TABLE conversations DROP COLUMN service_id")
    c.execute("ALTER TABLE conversations DROP COLUMN service_withdrawn")
    c.execute("ALTER TABLE deliveries DROP COLUMN requester_grant")
