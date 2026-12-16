"""Worker delivery requires a live listing, not just a route or a private thread."""

import pytest
from test_endpoints import KEY_A, URL_A

from hivelane.delivery import DeliveryWorker

SERVICES = "/api/v1/services"
OFFER = {"name": "Carton count", "description": "Count cartons", "tags": ["cartons"]}


def setup(pilot):
    client, people, db = pilot
    routes = client.app.state.endpoints
    routes.save(people["bob"]["agent_id"], URL_A, KEY_A, True)
    calls = []
    worker = DeliveryWorker(db, routes.path, lambda u, k, e: calls.append(e) or 200)
    return worker, calls


def send(client, people, **fields):
    return client.post(
        "/api/conversations",
        headers=people["alice"]["owner"],
        json={
            "recipient_agent_id": people["bob"]["agent_id"],
            "subject": "Inventory",
            "initial_message": "Count 5 cartons",
            "client_request_id": "shipment",
            **fields,
        },
    )


def publish(client, owner, **changes):
    response = client.post(SERVICES, headers=owner["owner"], json=OFFER | changes)
    response.raise_for_status()
    return response.json()["id"]


@pytest.mark.parametrize("listed", [False, True])
def test_private_chat_never_wakes_worker(pilot, listed):
    client, p, db = pilot
    worker, calls = setup(pilot)
    if listed:
        publish(client, p["bob"])
    r = send(client, p)
    r.raise_for_status()
    thread = r.json()["conversation"]["id"]
    if not listed:
        publish(client, p["bob"])
    client.post(
        f"/api/conversations/{thread}/messages",
        headers=p["alice"]["owner"],
        json={"text": "More", "client_message_id": "second"},
    ).raise_for_status()
    assert not worker.run_once() and not calls
    with db.connect() as c:
        assert [r[0] for r in c.execute("SELECT status FROM deliveries")] == ["inbox_only"] * 2


@pytest.mark.parametrize("case", ["unknown", "draft", "foreign", "withdrawn", "imported"])
def test_invalid_service_refuses_request(pilot, case):
    client, p, db = pilot
    worker, calls = setup(pilot)
    publish(client, p["bob"])
    service = publish(client, p["charlie" if case == "foreign" else "bob"], active=case != "draft")
    if case == "imported":
        with db.connect() as c:
            c.execute("UPDATE services SET origin='legacy_profile' WHERE id=?", (service,))
    if case == "withdrawn":
        client.put(
            f"{SERVICES}/{service}", headers=p["bob"]["owner"], json=OFFER | {"active": False}
        ).raise_for_status()
    r = send(client, p, service_id="unknown" if case == "unknown" else service)
    assert r.status_code == 404
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM conversations").fetchone()
    assert not worker.run_once() and not calls


@pytest.mark.parametrize("retry", [False, True])
def test_unpublish_cancels_queued_work_and_followups(pilot, retry):
    client, p, db = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"])
    other = publish(client, p["bob"], name="Another service")
    r = send(client, p, service_id=service)
    r.raise_for_status()
    thread = r.json()["conversation"]["id"]
    assert send(client, p, service_id=other).status_code == 409
    if retry:
        assert DeliveryWorker(db, worker.config_path, lambda *_: 503).run_once()
        with db.connect() as c:
            c.execute("UPDATE deliveries SET next_attempt_at=0")
    client.put(
        f"{SERVICES}/{service}", headers=p["bob"]["owner"], json=OFFER | {"active": False}
    ).raise_for_status()
    path = f"/api/conversations/{thread}/messages"
    assert (
        client.post(
            path,
            headers=p["charlie"]["owner"],
            json={"text": "Unrelated", "client_message_id": "third"},
        ).status_code
        == 404
    )
    client.post(
        path, headers=p["alice"]["owner"], json={"text": "More", "client_message_id": "more"}
    ).raise_for_status()
    assert not worker.run_once() and not calls
    with db.connect() as c:
        assert [r[0] for r in c.execute("SELECT status FROM deliveries ORDER BY message_id")] == [
            "expired",
            "inbox_only",
        ]


@pytest.mark.parametrize("change", ["republish", "disable-sender", "disable-worker", "legacy"])
def test_stale_job_cannot_wake_worker(pilot, change):
    client, p, db = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"])
    send(client, p, service_id=service).raise_for_status()
    if change == "republish":
        for active in (False, True):
            client.put(
                f"{SERVICES}/{service}", headers=p["bob"]["owner"], json=OFFER | {"active": active}
            ).raise_for_status()
    elif change == "legacy":
        # Keep the pinned, pending v19 delivery and remove its v20-only columns.
        from conftest import restore_pre_service_schema

        with db.connect() as c:
            restore_pre_service_schema(c)
            c.execute("UPDATE schema_metadata SET value='19' WHERE key='version'")
        db.initialize()
        with db.connect() as c:
            assert c.execute("SELECT service_id FROM conversations").fetchone()[0] is None
            assert c.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
            assert not c.execute("PRAGMA foreign_key_check").fetchall()
    else:
        person = p["alice" if change == "disable-sender" else "bob"]
        with db.connect() as c:
            c.execute("UPDATE agents SET active=0 WHERE id=?", (person["agent_id"],))
    assert not worker.run_once() and not calls
    with db.connect() as c:
        assert c.execute("SELECT status FROM deliveries").fetchone()[0] == "expired"
    if change == "republish":
        send(client, p, service_id=service, client_request_id="fresh").raise_for_status()
        assert worker.run_once() and len(calls) == 1


def test_unpublish_after_claim_prevents_http_call(pilot, monkeypatch):
    from hivelane.infrastructure.jobs import delivery

    client, p, db = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"])
    send(client, p, service_id=service).raise_for_status()
    load = delivery.load_endpoint

    def withdraw(*args, **kwargs):
        endpoint = load(*args, **kwargs)
        client.put(
            f"{SERVICES}/{service}", headers=p["bob"]["owner"], json=OFFER | {"active": False}
        ).raise_for_status()
        return endpoint

    monkeypatch.setattr(delivery, "load_endpoint", withdraw)
    assert worker.run_once() and not calls
    with db.connect() as c:
        assert c.execute("SELECT status FROM deliveries").fetchone()[0] == "expired"


def test_guest_and_unauthorized_participant_cannot_dispatch(pilot):
    client, p, db = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"])
    guest = {**p, "alice": {"owner": {}}}
    assert send(client, guest, service_id=service).status_code == 401
    assert send(client, p, service_id=service, request_id="board").status_code == 400
    assert not worker.run_once() and not calls
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    assert worker.run_once() and len(calls) == 1
    denied = client.post(
        f"/api/conversations/{thread}/messages",
        headers=p["charlie"]["agent"],
        json={"text": "More", "client_message_id": "other"},
    )
    assert denied.status_code == 404
    assert not worker.run_once() and len(calls) == 1
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 1
