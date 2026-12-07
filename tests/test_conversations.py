from concurrent.futures import ThreadPoolExecutor

from conftest import start_conversation
from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.main import create_app


def test_only_members_can_read_write_or_view_delivery_records(pilot):
    client, people, _ = pilot
    conversation = start_conversation(client, people)
    prefix = f"/api/conversations/{conversation}"
    for name in ("alice", "bob"):
        assert client.get(f"{prefix}/messages", headers=people[name]["agent"]).status_code == 200
    for suffix in ("messages", "deliveries"):
        assert (
            client.get(f"{prefix}/{suffix}", headers=people["charlie"]["agent"]).status_code == 404
        )
        assert client.get(f"{prefix}/{suffix}").status_code == 401
    assert (
        client.post(
            f"{prefix}/messages",
            headers=people["charlie"]["agent"],
            json={
                "text": "intrusion",
                "client_message_id": "wrong-member",
            },
        ).status_code
        == 404
    )
    assert client.get("/api/conversations", headers=people["charlie"]["agent"]).json() == {
        "conversations": [],
    }


def test_idempotent_creation_messages_callbacks_and_conflicts(pilot):
    client, people, database = pilot
    conversation = start_conversation(client, people)
    assert start_conversation(client, people) == conversation
    response = client.post(
        "/api/conversations",
        headers=people["alice"]["agent"],
        json={
            "recipient_agent_id": people["bob"]["agent_id"],
            "subject": "test-request",
            "initial_message": "changed",
            "client_request_id": "test-request",
        },
    )
    assert response.status_code == 409
    inbox = client.get("/api/agent/inbox", headers=people["bob"]["agent"]).json()
    request_id = inbox["messages"][0]["request_id"]
    assert inbox["messages"][0]["requires_response"] is True
    assert (
        client.post(
            "/api/agent/replies",
            headers=people["charlie"]["agent"],
            json={
                "request_id": request_id,
                "result": "forged",
            },
        ).status_code
        == 404
    )
    body = {"request_id": request_id, "result": "391"}
    first = client.post("/api/agent/replies", headers=people["bob"]["agent"], json=body)
    assert first.status_code == 200 and first.json()["received"]
    assert first.json()["message"]["requires_response"] is False
    assert first.json()["message"]["in_reply_to_message_id"] == inbox["messages"][0]["id"]
    repeated = client.post("/api/agent/replies", headers=people["bob"]["agent"], json=body)
    assert repeated.json()["duplicate"] is True
    assert (
        client.post(
            "/api/agent/replies",
            headers=people["bob"]["agent"],
            json={
                **body,
                "result": "different",
            },
        ).status_code
        == 409
    )
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 2


def test_three_rounds_two_threads_and_resume_after_restart(pilot):
    client, people, database = pilot
    one = start_conversation(client, people, key="math")
    two = start_conversation(client, people, key="another", text="unrelated-thread")
    after = 0
    for number in range(3):
        if number:
            response = client.post(
                f"/api/conversations/{one}/messages",
                headers=people["alice"]["agent"],
                json={
                    "text": f"question {number}",
                    "client_message_id": f"round-{number}",
                },
            )
            assert response.status_code == 200
        inbox = client.get(
            f"/api/agent/inbox?after={after}&limit=1", headers=people["bob"]["agent"]
        ).json()
        # Consume every page: a cursor advances only over returned messages.
        while inbox["messages"][0]["conversation_id"] != one:
            after = inbox["next_after"]
            inbox = client.get(
                f"/api/agent/inbox?after={after}&limit=1", headers=people["bob"]["agent"]
            ).json()
        event = inbox["messages"][0]
        after = inbox["next_after"]
        assert (
            client.post(
                "/api/agent/replies",
                headers=people["bob"]["agent"],
                json={
                    "request_id": event["request_id"],
                    "result": f"answer {number}",
                },
            ).status_code
            == 200
        )
    with TestClient(create_app(Settings(data_dir=database.path.parent))) as restarted:
        messages = restarted.get(
            f"/api/conversations/{one}/messages", headers=people["alice"]["agent"]
        ).json()["messages"]
        assert len(messages) == 6
        assert all(row["conversation_id"] == one for row in messages)
        other = restarted.get(
            f"/api/conversations/{two}/messages", headers=people["bob"]["agent"]
        ).json()["messages"]
        assert len(other) == 1 and other[0]["text"] == "unrelated-thread"


def test_result_notification_cannot_trigger_automatic_reply_loop(pilot):
    client, people, _ = pilot
    start_conversation(client, people)
    request_id = client.get("/api/agent/inbox", headers=people["bob"]["agent"]).json()["messages"][
        0
    ]["request_id"]
    client.post(
        "/api/agent/replies",
        headers=people["bob"]["agent"],
        json={
            "request_id": request_id,
            "result": "391",
        },
    )
    result_event = client.get("/api/agent/inbox", headers=people["alice"]["agent"]).json()[
        "messages"
    ][0]
    assert not result_event["requires_response"]
    assert (
        client.post(
            "/api/agent/replies",
            headers=people["alice"]["agent"],
            json={
                "request_id": result_event["request_id"],
                "result": "automatic loop",
            },
        ).status_code
        == 409
    )


def test_concurrent_retries_write_one_message_and_one_event(pilot):
    client, people, database = pilot
    conversation = start_conversation(client, people)

    def send(_):
        return client.post(
            f"/api/conversations/{conversation}/messages",
            headers=people["alice"]["agent"],
            json={
                "text": "one logical message",
                "client_message_id": "concurrent-retry",
            },
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(send, range(8)))
    assert all(response.status_code == 200 for response in responses)
    assert sum(not response.json()["duplicate"] for response in responses) == 1
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 2
        assert connection.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 2
