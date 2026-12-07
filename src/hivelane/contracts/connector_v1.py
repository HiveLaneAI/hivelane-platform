"""An MCP source returns one import batch, or None when its cursor is current."""

from typing import Protocol

from hivelane.contracts.data_v1 import SyncBatch


class DataConnector(Protocol):
    connector_id: str

    def sync(self, connection_id: str, cursor: str | None) -> SyncBatch | None: ...
