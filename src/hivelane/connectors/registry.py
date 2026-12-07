"""Select the MCP source modules available to this Platform and its sync runner."""

from hivelane.connectors import project_feed
from hivelane.contracts.connector_v1 import DataConnector

ENABLED_CONNECTORS: dict[str, DataConnector] = {
    "project-feed": project_feed,
}


def selected_connectors(value: str | None) -> dict[str, DataConnector]:
    """An unset selection uses the registered defaults. An empty selection disables them."""
    if value is None:
        return ENABLED_CONNECTORS
    names = {name.strip() for name in value.split(",") if name.strip()}
    unknown = names.difference(ENABLED_CONNECTORS)
    if unknown:
        raise ValueError("Unknown HIVELANE_SOURCE_CONNECTORS: " + ", ".join(sorted(unknown)))
    return {name: ENABLED_CONNECTORS[name] for name in sorted(names)}
