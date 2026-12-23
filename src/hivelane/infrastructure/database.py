import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from hivelane.infrastructure.migrations import migrate


class Connection(sqlite3.Connection):
    """Carry the instance's intake policy into reads and atomic admission checks."""

    worker_availability = None


class Database:
    worker_availability = None

    def __init__(self, path: Path):
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Create privately before opening SQLite; leave existing files untouched.
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self.connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_metadata "
                "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT OR IGNORE INTO schema_metadata (key, value) VALUES ('version', '0')"
            )
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            # Table rebuilds need FK enforcement disabled before the transaction.
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute("BEGIN IMMEDIATE")
            migrate(connection)
            if connection.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Migration failed foreign-key verification")

    @contextmanager
    def connect(self):
        # Only initialize() creates the file. Background jobs must fail if it disappears.
        uri = self.path.resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=10, factory=Connection)) as connection:
            connection.worker_availability = self.worker_availability
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            with connection:
                yield connection

    @contextmanager
    def observe_commits(self):
        # data_version is local to one connection. An SSE stream samples it
        # serially on pool threads, without holding a transaction between polls.
        with closing(
            sqlite3.connect(
                self.path.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False
            )
        ) as connection:
            yield lambda: connection.execute("PRAGMA data_version").fetchone()[0]

    def check(self) -> None:
        # Read-only health checks must not recreate a missing database.
        with closing(
            sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)
        ) as connection:
            row = connection.execute(
                "SELECT value FROM schema_metadata WHERE key = 'version'"
            ).fetchone()
            if row is None:
                raise sqlite3.DatabaseError("Schema metadata is missing")
