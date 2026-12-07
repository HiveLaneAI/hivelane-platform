"""Dispatch an owned source through an enabled module and submit one batch."""

import os

from hivelane.adapters.client import AgentClient
from hivelane.connectors.registry import selected_connectors


def sync_page(platform, connection_id: str, *, expected_provider: str | None = None) -> str:
    sources = platform.call("/api/v1/sources")["connections"]
    source = next((row for row in sources if row["id"] == connection_id), None)
    if source is None or not source["active"]:
        raise ValueError("Choose an active source connection owned by this account")
    if source.get("automatic_sync_enabled") == 0:
        raise ValueError("Sync is off for this connector")
    provider = source["provider"]
    if expected_provider and expected_provider != provider:
        raise ValueError(f"This command requires a {expected_provider} connection")
    connector = selected_connectors(os.environ.get("HIVELANE_SOURCE_CONNECTORS")).get(provider)
    if connector is None:
        raise ValueError(f"No MCP source module is enabled for {provider}")
    if source.get("connector") != connector.connector_id:
        raise ValueError(f"Platform and this runner must enable the same connector for {provider}")
    cursor = source["cursor"]
    batch = connector.sync(connection_id, cursor)
    if batch is None:
        return f"{provider} is up to date."
    if batch.expected_cursor != cursor:
        raise ValueError("Connector returned a batch for a different cursor")
    result = platform.call(f"/api/v1/sources/{connection_id}/sync", "POST", batch.model_dump())
    return f"Revision {batch.next_cursor}: {result['imported']} changes acknowledged."


def sync_from_environment(connection_id: str, *, expected_provider: str | None = None) -> str:
    platform = AgentClient(os.environ["HIVELANE_BASE_URL"], os.environ["HIVELANE_OWNER_TOKEN"])
    return sync_page(platform, connection_id, expected_provider=expected_provider)
