"""Pull adapters return a batch. Credentials never appear in this contract."""

from typing import Protocol

from hivelane.contracts.data_v1 import SyncBatch


class DataConnector(Protocol):
    def sync(self, connection_id: str, cursor: str | None) -> SyncBatch: ...
