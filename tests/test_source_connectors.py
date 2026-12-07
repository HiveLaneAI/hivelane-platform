from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from hivelane.connectors.registry import ENABLED_CONNECTORS
from hivelane.connectors.runner import sync_page
from hivelane.contracts.data_v1 import SyncBatch


def test_named_module_drives_owned_source_and_resumes_at_acknowledged_cursor(pilot, monkeypatch):
    client, people, _ = pilot
    owner = people["alice"]["owner"]

    def call(path, method="GET", body=None):
        response = client.request(method, path, json=body, headers=owner)
        response.raise_for_status()
        return response.json()

    read = Mock(side_effect=[SyncBatch(client_key="page-1", next_cursor="1", records=[]), None])
    module = SimpleNamespace(connector_id="portfolio-v1", sync=read)
    monkeypatch.setitem(ENABLED_CONNECTORS, "portfolio", module)
    path = "/api/v1/sources"
    source = call(path, "POST", {"provider": "portfolio", "namespace": "fixture"})
    assert source["connector"] == module.connector_id
    identifier = source["id"]
    platform = SimpleNamespace(call=call)
    assert "acknowledged" in sync_page(platform, identifier)
    assert "up to date" in sync_page(platform, identifier)
    assert [args.args for args in read.call_args_list] == [(identifier, None), (identifier, "1")]

    monkeypatch.delitem(ENABLED_CONNECTORS, "portfolio")
    assert call(path)["connections"][0]["connector"] == "manual-v1"
    with pytest.raises(ValueError, match="No MCP source module is enabled"):
        sync_page(platform, identifier)
    assert read.call_count == 2


@pytest.mark.parametrize(
    ("sources", "error"),
    [
        ([], "active source connection owned"),
        ([{"id": "mine", "active": False}], "active source connection owned"),
        (
            [{"id": "mine", "active": True, "provider": "project-feed"}],
            "enable the same connector",
        ),
        (
            [{"id": "mine", "active": True, "provider": "project-feed", "connector": "manual-v1"}],
            "enable the same connector",
        ),
    ],
)
def test_unavailable_connections_stop_before_read_or_write(sources, error, monkeypatch):
    read = Mock()
    monkeypatch.setitem(
        ENABLED_CONNECTORS,
        "project-feed",
        SimpleNamespace(connector_id="project-feed-v1", sync=read),
    )
    platform = Mock()
    platform.call.return_value = {"connections": sources}
    with pytest.raises(ValueError, match=error):
        sync_page(platform, "mine")
    read.assert_not_called()
    platform.call.assert_called_once_with("/api/v1/sources")


@pytest.fixture
def idle_queue(monkeypatch):
    from hivelane.connectors.activity import SourceActivity

    async def wait(self, stopped):
        await stopped.wait()

    monkeypatch.setattr(SourceActivity, "run", wait)


def test_owner_opt_in_and_refresh_from_cookie_and_mcp(idle_queue, pilot, monkeypatch):
    import time

    client, people, database = pilot
    queue = client.app.state.source_activity
    owner, other = people["alice"]["owner"], people["bob"]["owner"]
    mcp = {**people["alice"]["agent"], "X-Hivelane-Client": "mcp"}
    cookie = {"X-Hivelane-Client": "browser"}
    client.post(
        "https://testserver/api/auth/login",
        headers=cookie,
        json={"username": "alice", "password": "changed-test-password"},
    ).raise_for_status()
    read = Mock(
        side_effect=[SyncBatch(client_key="first", next_cursor="1", records=[]), None, None, None]
    )
    monkeypatch.setitem(
        ENABLED_CONNECTORS, "portfolio", SimpleNamespace(connector_id="portfolio-v1", sync=read)
    )
    settings = "/api/v1/connector-settings"
    path = settings + "/portfolio"

    def preference(headers):
        return next(
            s
            for s in client.get(settings, headers=headers).json()["connectors"]
            if s["provider"] == "portfolio"
        )

    assert not preference(owner)["enabled"]
    assert client.put(path, headers=mcp, json={"enabled": True}).status_code == 403
    assert client.get("https://testserver/api/auth/session", headers=cookie).json()["authenticated"]
    client.get("/api/me", headers=mcp).raise_for_status()
    assert not queue.process_one()
    client.put(path, headers=owner, json={"enabled": True}).raise_for_status()
    client.put(path, headers=owner, json={"enabled": True}).raise_for_status()
    assert preference(owner)["pending"] and not preference(other)["enabled"]
    assert queue.process_one() and queue.process_one() and not queue.process_one()
    assert preference(owner)["synced_at"]
    client.get("/api/me", headers=mcp).raise_for_status()
    assert not queue.process_one()
    for trigger in (
        lambda: client.get("https://testserver/api/auth/session", headers=cookie),
        lambda: client.get("/api/me", headers=mcp),
    ):
        with database.connect() as c:
            c.execute("UPDATE connector_sync_settings SET synced_at=?", (time.time() - 25 * 3600,))
        trigger().raise_for_status()
        assert queue.process_one() and not queue.process_one()
    assert read.call_count == 4
    client.put(path, headers=owner, json={"enabled": False}).raise_for_status()
    with database.connect() as c:
        c.execute("UPDATE connector_sync_settings SET synced_at=0")
    assert client.get("https://testserver/api/auth/session", headers=cookie).json()["authenticated"]
    client.get("/api/me", headers=mcp).raise_for_status()
    assert not queue.process_one() and not preference(owner)["enabled"] and read.call_count == 4


def test_stop_discards_inflight_page_and_revoked_connection_is_not_reused(
    idle_queue, pilot, monkeypatch
):
    client, people, _ = pilot
    queue = client.app.state.source_activity
    owner = people["alice"]["owner"]
    path = "/api/v1/connector-settings/portfolio"

    def enable(on):
        client.put(path, headers=owner, json={"enabled": on}).raise_for_status()

    batch = SyncBatch(client_key="raced", next_cursor="1", records=[])

    def read(identifier, cursor):
        enable(False)
        return batch

    monkeypatch.setitem(
        ENABLED_CONNECTORS, "portfolio", SimpleNamespace(connector_id="portfolio-v1", sync=read)
    )
    enable(True)
    assert queue.process_one() and not queue.process_one()
    sources = "/api/v1/sources"
    (source,) = client.get(sources, headers=owner).json()["connections"]
    assert source["cursor"] is None and not source["automatic_sync_enabled"]
    identifier = source["id"]
    assert (
        client.post(
            f"{sources}/{identifier}/sync", headers=owner, json=batch.model_dump()
        ).status_code
        == 409
    )
    enable(True)
    client.delete(f"{sources}/{identifier}", headers=owner).raise_for_status()
    assert not queue.process_one()
    enable(True)
    connections = client.get(sources, headers=owner).json()["connections"]
    assert len(connections) == 2
    assert [row["id"] for row in connections if not row["active"]] == [identifier]


def test_instance_selection_applies_to_api_runner_and_preexisting_queue(
    idle_queue, pilot, monkeypatch
):
    from fastapi.testclient import TestClient

    from hivelane.config import Settings
    from hivelane.main import create_app

    client, people, db = pilot
    owner = people["alice"]["owner"]
    route = "/api/v1/connector-settings"
    client.put(route + "/project-feed", headers=owner, json={"enabled": True}).raise_for_status()
    source = client.get("/api/v1/sources", headers=owner).json()["connections"][0]
    monkeypatch.setenv("HIVELANE_DATA_DIR", str(db.path.parent))
    monkeypatch.setenv("HIVELANE_SOURCE_CONNECTORS", "")
    with TestClient(create_app(Settings.from_environment())) as other:
        assert other.get(route, headers=owner).json() == {"connectors": []}
        assert (
            other.put(route + "/project-feed", headers=owner, json={"enabled": True}).status_code
            == 404
        )
        assert not other.app.state.source_activity.process_one()
        listed = other.get("/api/v1/sources", headers=owner).json()["connections"][0]
        assert listed["connector"] != source["connector"]
        assert (
            other.post(
                "/api/v1/sources/" + source["id"] + "/sync",
                headers=owner,
                json={"client_key": "disabled", "next_cursor": "1", "records": []},
            ).status_code
            == 409
        )
    platform = Mock()
    platform.call.return_value = {"connections": [source]}
    with pytest.raises(ValueError, match="enabled"):
        sync_page(platform, source["id"])
    assert client.get(route, headers=owner).json()["connectors"][0]["enabled"]


def test_unknown_instance_source_is_rejected_on_startup(monkeypatch, tmp_path):
    from hivelane.config import Settings
    from hivelane.main import create_app

    monkeypatch.setenv("HIVELANE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HIVELANE_SOURCE_CONNECTORS", "unregistered")
    with pytest.raises(ValueError, match="unregistered"):
        create_app(Settings.from_environment())
