import json
from concurrent.futures import ThreadPoolExecutor

URL_A = "https://api2.cursor.sh/automations/webhook/00000000-0000-0000-0000-000000000001"
URL_B = "https://api2.cursor.sh/automations/webhook/00000000-0000-0000-0000-000000000002"
KEY_A = "synthetic-owner-a-key-not-a-real-key"
KEY_B = "synthetic-owner-b-key-not-a-real-key"


def test_only_owner_can_save_own_webhook_and_key_is_never_returned(pilot):
    client, people, database = pilot
    payload = {"url": URL_A, "token": KEY_A, "enabled": True}
    assert (
        client.put("/api/bot/webhook", headers=people["alice"]["agent"], json=payload).status_code
        == 403
    )
    assert client.get("/api/bot/webhook", headers=people["alice"]["agent"]).status_code == 403
    response = client.put("/api/bot/webhook", headers=people["alice"]["owner"], json=payload)
    assert response.status_code == 200 and KEY_A not in response.text
    own = client.get("/api/bot/webhook", headers=people["alice"]["owner"])
    other = client.get("/api/bot/webhook", headers=people["bob"]["owner"])
    assert own.json()["configured"] and own.json()["url"] == URL_A
    assert KEY_A not in own.text and not other.json()["configured"]
    assert (
        client.put(
            "/api/bot/webhook",
            headers=people["alice"]["owner"],
            json={
                "url": URL_A,
                "enabled": False,
            },
        ).status_code
        == 200
    )
    saved = json.loads((database.path.parent / "bot-endpoints.json").read_text())
    assert saved[people["alice"]["agent_id"]]["token"] == KEY_A
    assert not saved[people["alice"]["agent_id"]]["enabled"]


def test_concurrent_owners_do_not_overwrite_each_other(pilot):
    client, people, database = pilot

    def save(name, url, key):
        return client.put(
            "/api/bot/webhook",
            headers=people[name]["owner"],
            json={
                "url": url,
                "token": key,
                "enabled": True,
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(save, "alice", URL_A, KEY_A)
        b = pool.submit(save, "bob", URL_B, KEY_B)
        assert a.result().status_code == b.result().status_code == 200
    path = database.path.parent / "bot-endpoints.json"
    entries = json.loads(path.read_text())
    assert entries[people["alice"]["agent_id"]]["token"] == KEY_A
    assert entries[people["bob"]["agent_id"]]["token"] == KEY_B
    assert path.stat().st_mode & 0o777 == 0o600


def test_invalid_webhook_and_extra_identity_are_rejected_without_echoing_key(pilot):
    client, people, database = pilot
    for payload in (
        {"url": "http://127.0.0.1/private", "token": KEY_A, "enabled": True},
        {"url": URL_A, "token": KEY_A, "enabled": True, "agent_id": people["bob"]["agent_id"]},
        {"url": URL_A, "token": "sensitive-invalid", "enabled": True},
    ):
        response = client.put("/api/bot/webhook", headers=people["alice"]["owner"], json=payload)
        assert response.status_code == 422
        assert KEY_A not in response.text and "sensitive-invalid" not in response.text
    assert not (database.path.parent / "bot-endpoints.json").exists()


def test_external_endpoint_policy_uses_exact_destinations_and_is_rechecked(tmp_path):
    import pytest

    from hivelane.delivery import ConfigurationError, load_endpoint
    from hivelane.endpoints import EndpointStore
    from hivelane.errors import DomainError

    url = "https://worker.example/events"
    path = tmp_path / "worker-endpoints.json"
    endpoints = EndpointStore(path, (url,))
    for candidate in ("https://worker.example/other", url + "?v=1", "http://worker.example/events"):
        with pytest.raises(DomainError):
            endpoints.save("worker", candidate, KEY_B, True)
    endpoints.save("worker", url, KEY_B, True)
    assert load_endpoint(path, "worker", approved_urls=(url,)) == (url, KEY_B)
    with pytest.raises(ConfigurationError):
        load_endpoint(path, "worker")
    assert EndpointStore(path).delivery_targets() == {}
