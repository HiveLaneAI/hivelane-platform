"""Select the MCP source modules available to this Platform and its sync runner."""

from hivelane.connectors import project_feed
from hivelane.contracts.connector_v1 import DataConnector

ENABLED_CONNECTORS: dict[str, DataConnector] = {
    "project-feed": project_feed,
}
