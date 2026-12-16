import hashlib

import pytest
from conftest import start_conversation, start_job
from test_delivery import bot_config

from hivelane.delivery import DeliveryWorker


def upload(
    client,
    people,
    conversation,
    *,
    key="file-1",
    content=b"value\n17\n23\n",
    filename="numbers.csv",
    person="alice",
):
    return client.post(
        f"/api/conversations/{conversation}/attachments",
        headers=people[person]["agent"],
        data={
            "client_message_id": key,
            "text": "Read the attached file.",
            "requires_response": "true",
        },
        files={"file": (filename, content, "text/html")},
    )


def test_private_file_round_trip_metadata_in_history_inbox_and_webhook(pilot, tmp_path):
    client, people, database = pilot
    config = bot_config(tmp_path, people)
    conversation = start_job(client, people)
    content = b"value\n" + b"12345\n" * 12000  # File requests can exceed the JSON limit.
    sent = upload(client, people, conversation, content=content, filename="數據.csv")
    assert sent.status_code == 200, sent.text
    message = sent.json()
    metadata = message["attachments"][0]
    assert metadata["size_bytes"] == len(content)
    assert metadata["media_type"] == "text/csv"  # Not the untrusted upload header.
    assert metadata["sha256"] == hashlib.sha256(content).hexdigest()
    assert "content" not in metadata and "token" not in metadata["download_path"]
    response = client.get(metadata["download_path"], headers=people["bob"]["agent"])
    assert response.content == content and response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["cache-control"] == "no-store"
    partial = client.get(
        metadata["download_path"], headers={**people["bob"]["agent"], "Range": "bytes=1-20"}
    )
    assert partial.status_code == 206 and partial.content == content[1:21]
    with database.connect() as c:
        stored = c.execute("SELECT content,storage_key FROM attachments").fetchone()
        assert stored["content"] is None
        assert (
            database.path.parent / "attachments" / stored["storage_key"]
        ).read_bytes() == content
    assert client.get(metadata["download_path"]).status_code == 401
    assert (
        client.get(metadata["download_path"], headers=people["charlie"]["agent"]).status_code == 404
    )
    history = client.get(
        f"/api/conversations/{conversation}/messages", headers=people["bob"]["agent"]
    )
    assert history.json()["messages"][-1]["attachments"] == [metadata]
    inbox = client.get("/api/agent/inbox", headers=people["bob"]["agent"]).json()["messages"]
    assert inbox[-1]["attachments"] == [metadata]
    events = []
    worker = DeliveryWorker(database, config, sender=lambda u, t, p: events.append(p) or 200)
    assert worker.run_once() and worker.run_once()
    assert events[-1]["attachments"] == [metadata]
    assert content.decode() not in str(events[-1])


def test_file_idempotency_includes_bytes_filename_and_presence(pilot):
    client, people, database = pilot
    conversation = start_conversation(client, people)
    first = upload(client, people, conversation).json()
    again = upload(client, people, conversation).json()
    assert again["duplicate"] and first["id"] == again["id"]
    assert again["attachments"] == first["attachments"]
    assert upload(client, people, conversation, content=b"changed").status_code == 409
    assert upload(client, people, conversation, filename="other.csv").status_code == 409
    plain = client.post(
        f"/api/conversations/{conversation}/messages",
        headers=people["alice"]["agent"],
        json={"text": "Read the attached file.", "client_message_id": "file-1"},
    )
    assert plain.status_code == 409
    with database.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 2
    assert len(list((database.path.parent / "attachments").iterdir())) == 1


@pytest.mark.parametrize(
    "filename", ["../secret.txt", "sub/file.txt", "a\\b.txt", "bad\u202ename.txt", "x" * 241]
)
def test_unsafe_filenames_are_rejected(pilot, filename):
    client, people, _ = pilot
    conversation = start_conversation(client, people)
    assert upload(client, people, conversation, filename=filename).status_code == 422


def test_size_permissions_and_body_limit(pilot, monkeypatch):
    monkeypatch.setattr("hivelane.infrastructure.attachment_files.MAX_FILE_BYTES", 65536)
    client, people, _ = pilot
    conversation = start_conversation(client, people)
    assert upload(client, people, conversation, content=b"").status_code == 413
    assert upload(client, people, conversation, content=b"x" * 65537).status_code == 413
    assert upload(client, people, conversation, person="charlie").status_code == 404
    assert (
        client.post(
            "/api/search", headers=people["alice"]["agent"], content=b"x" * 65537
        ).status_code
        == 413
    )


def test_file_message_and_outbox_are_atomic(pilot):
    client, people, database = pilot
    conversation = start_conversation(client, people)
    with database.connect() as c:
        c.execute(
            "CREATE TRIGGER reject_file_event BEFORE INSERT ON deliveries "
            "BEGIN SELECT RAISE(ABORT, 'failure'); END"
        )
    response = upload(client, people, conversation)
    assert response.status_code == 503
    with database.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    assert list((database.path.parent / "attachments").iterdir()) == []


def test_chunked_request_limit_and_single_file_contract(pilot, monkeypatch):
    client, people, database = pilot
    conversation = start_conversation(client, people)
    monkeypatch.setattr("hivelane.middleware.MAX_FILE_BYTES", 32)
    opening = (
        b'--boundary\r\nContent-Disposition: form-data; name="client_message_id"\r\n\r\n'
        b'chunked\r\n--boundary\r\nContent-Disposition: form-data; name="file"; '
        b'filename="large.pptx"\r\nContent-Type: application/octet-stream\r\n\r\n'
    )

    def chunks():
        yield opening
        for _ in range(70):
            yield b"x" * 1024
        yield b"\r\n--boundary--\r\n"

    response = client.post(
        f"/api/conversations/{conversation}/attachments",
        headers={
            **people["alice"]["agent"],
            "Content-Type": "multipart/form-data; boundary=boundary",
        },
        content=chunks(),
    )
    assert response.status_code == 413
    with database.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM attachments").fetchone()[0] == 0
    monkeypatch.undo()
    response = client.post(
        f"/api/conversations/{conversation}/attachments",
        headers=people["alice"]["agent"],
        data={"client_message_id": "two-files"},
        files=[("file", ("one.txt", b"one")), ("file", ("two.txt", b"two"))],
    )
    assert response.status_code == 400


def test_disk_error_does_not_create_a_message(pilot, monkeypatch):
    client, people, database = pilot
    conversation = start_conversation(client, people)

    def full_disk(_):
        raise OSError("synthetic disk full")

    monkeypatch.setattr(client.app.state.attachments.files, "stage", full_disk)
    assert upload(client, people, conversation).status_code == 503
    with database.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 1
