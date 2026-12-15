import json
import os

import pytest
from conftest import start_conversation

from hivelane.delivery import ConfigurationError, DeliveryWorker, load_endpoint


def bot_config(tmp_path, people):
    path = tmp_path / "data" / "bot-endpoints.json"
    path.write_text(
        json.dumps(
            {
                people["bob"]["agent_id"]: {
                    "url": "https://api2.cursor.sh/automations/webhook/00000000-0000-0000-0000-000000000000",
                    "token": "synthetic-test-secret-not-a-real-key",
                    "enabled": True,
                }
            }
        )
    )
    path.chmod(0o600)
    return path


def test_transient_failures_retry_three_times_with_history_and_survive_restart(pilot, tmp_path):
    client, people, database = pilot
    config = bot_config(tmp_path, people)
    conversation = start_conversation(client, people)
    calls = []

    def failed_sender(url, token, payload):
        calls.append(payload)
        return 503

    for _ in range(3):
        # New worker instance demonstrates recovery from durable state.
        worker = DeliveryWorker(database, config, sender=failed_sender)
        assert worker.run_once()
        with database.connect() as connection:
            connection.execute("UPDATE deliveries SET next_attempt_at=0")
    assert not worker.run_once()
    assert len(calls) == 3
    assert len({event["request_id"] for event in calls}) == 1
    status = client.get(
        f"/api/conversations/{conversation}/deliveries", headers=people["alice"]["agent"]
    ).json()["deliveries"][0]
    assert status["status"] == "failed" and status["attempts"] == 3
    with database.connect() as connection:
        history = connection.execute("SELECT * FROM delivery_attempts").fetchall()
        assert len(history) == 3
        assert all(row["http_status"] == 503 for row in history)


def test_accepted_notification_is_not_a_completed_reply_and_auth_errors_do_not_retry(
    pilot, tmp_path
):
    client, people, database = pilot
    config = bot_config(tmp_path, people)
    conversation = start_conversation(client, people)
    worker = DeliveryWorker(database, config, sender=lambda *args: 200)
    assert worker.run_once()
    assert not worker.run_once()
    status = client.get(
        f"/api/conversations/{conversation}/deliveries", headers=people["alice"]["agent"]
    ).json()["deliveries"][0]
    assert status["status"] == "accepted"
    assert (
        len(
            client.get(
                f"/api/conversations/{conversation}/messages", headers=people["alice"]["agent"]
            ).json()["messages"]
        )
        == 1
    )
    start_conversation(client, people, key="authentication-failure")
    worker.sender = lambda *args: 401
    assert worker.run_once()
    assert not worker.run_once()
    with database.connect() as connection:
        assert (
            connection.execute("SELECT COUNT(*) FROM deliveries WHERE status='failed'").fetchone()[
                0
            ]
            == 1
        )


def test_fast_callback_during_send_does_not_get_overwritten(pilot, tmp_path):
    client, people, database = pilot
    config = bot_config(tmp_path, people)
    conversation = start_conversation(client, people)

    def real_http_contract_mock(url, token, event):
        assert event["request"] == "23*17"
        assert event["requires_response"] is True
        inbox = client.get("/api/agent/inbox", headers=people["bob"]["agent"]).json()["messages"]
        assert inbox[0]["request_id"] == event["request_id"]
        assert (
            client.post(
                "/api/agent/replies",
                headers=people["bob"]["agent"],
                json={
                    "request_id": event["request_id"],
                    "result": "391",
                },
            ).status_code
            == 200
        )
        return 200

    worker = DeliveryWorker(database, config, sender=real_http_contract_mock)
    assert worker.run_once()
    deliveries = client.get(
        f"/api/conversations/{conversation}/deliveries", headers=people["alice"]["agent"]
    ).json()["deliveries"]
    assert deliveries[0]["status"] == "replied"
    assert len(deliveries) == 2


def test_expired_claim_is_recovered_and_claim_cannot_be_owned_twice(pilot, tmp_path):
    client, people, database = pilot
    config = bot_config(tmp_path, people)
    start_conversation(client, people)
    worker = DeliveryWorker(database, config, sender=lambda *args: 200)
    abandoned = worker.claim()
    assert worker.claim() is None
    with database.connect() as connection:
        connection.execute("UPDATE deliveries SET lease_until=0")
    assert worker.run_once()
    with database.connect() as connection:
        event = connection.execute("SELECT * FROM deliveries").fetchone()
        assert event["status"] == "accepted" and event["attempts"] == 2
        attempt = connection.execute(
            "SELECT * FROM delivery_attempts WHERE id=?", (abandoned["lease_token"],)
        ).fetchone()
        assert attempt["error"] == "lease_expired"


def test_unconfigured_or_unsafe_endpoints_do_not_send(pilot, tmp_path):
    client, people, database = pilot
    start_conversation(client, people)
    calls = []
    worker = DeliveryWorker(database, None, sender=lambda *args: calls.append(args))
    assert not worker.run_once()
    assert calls == []
    with database.connect() as c:
        assert (
            c.execute("SELECT status,attempts FROM deliveries").fetchone()["status"] == "inbox_only"
        )
    path = bot_config(tmp_path, people)
    value = json.loads(path.read_text())
    value[people["bob"]["agent_id"]]["url"] = "http://127.0.0.1/private"
    path.write_text(json.dumps(value))
    with pytest.raises(ConfigurationError):
        load_endpoint(path, people["bob"]["agent_id"])
    if os.name == "posix":
        path = bot_config(tmp_path, people)
        path.chmod(0o644)
        with pytest.raises(ConfigurationError):
            load_endpoint(path, people["bob"]["agent_id"])


def test_webhook_worker_does_not_claim_other_adapters_events(pilot, tmp_path):
    client, people, database = pilot
    config = bot_config(tmp_path, people)
    start_conversation(client, people)
    client.post(
        "/api/conversations",
        headers=people["alice"]["agent"],
        json={
            "recipient_agent_id": people["charlie"]["agent_id"],
            "subject": "Other adapter",
            "initial_message": "Hello",
            "client_request_id": "other-adapter",
        },
    )
    worker = DeliveryWorker(database, config, sender=lambda *args: 200)
    assert worker.run_once() and not worker.run_once()
    with database.connect() as c:
        row = c.execute(
            "SELECT status,attempts FROM deliveries WHERE recipient_id=?",
            (people["charlie"]["agent_id"],),
        ).fetchone()
        assert dict(row) == {"status": "inbox_only", "attempts": 0}
