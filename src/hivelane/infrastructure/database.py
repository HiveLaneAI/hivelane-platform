import os
import sqlite3
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from threading import Lock

from hivelane.infrastructure.migrations import migrate


class Connection(sqlite3.Connection):
    """Carry the instance's intake policy into reads and atomic admission checks."""

    worker_availability = None


class _ReadScope:
    """Metadata for concurrent readers of the same authorized projection."""

    def __init__(self, version):
        self.lock = Lock()
        self.version = version
        self.users = 0
        self.seen = None
        self.values = {}

    @contextmanager
    def sample(self):
        # Sample before the reads. Any concurrent or external commit invalidates
        # the values on the next poll, including writes from another process.
        started = time.monotonic_ns()
        with self.lock:
            current = self.version(started)
            if current != self.seen:
                self.values.clear()
                self.seen = current
            yield self.values


class Database:
    worker_availability = None

    def __init__(self, path: Path):
        self.path = path
        self._scopes = {}
        self._scope_lock = Lock()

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
        # data_version is local to one connection. SSE readers sample it
        # serially on pool threads without a transaction between polls.
        with closing(
            sqlite3.connect(
                self.path.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False
            )
        ) as connection:
            yield lambda: connection.execute("PRAGMA data_version").fetchone()[0]

    def _commit_version(self, started):
        # Only share a sample taken *after* this poll began. A reconnect or
        # subsequent poll must see new commits without waiting out a cache TTL.
        with self._scope_lock:
            if self._sampled_at is None or started >= self._sampled_at:
                sample_time = time.monotonic_ns()
                self._generation = self._version()
                self._sampled_at = sample_time
            return self._generation

    @contextmanager
    def shared_reads(self, scope):
        """Keep metadata only while subscribed. Never share credential validation."""
        with self._scope_lock:
            if not self._scopes:
                self._observer = ExitStack()
                self._version = self._observer.enter_context(self.observe_commits())
                self._sampled_at = None
            if scope not in self._scopes:
                self._scopes[scope] = _ReadScope(self._commit_version)
            reader = self._scopes[scope]
            reader.users += 1
        try:
            yield reader
        finally:
            with self._scope_lock:
                reader.users -= 1
                if not reader.users:
                    del self._scopes[scope]
                if not self._scopes:
                    self._observer.close()
                    del self._version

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
