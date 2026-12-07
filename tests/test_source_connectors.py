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
