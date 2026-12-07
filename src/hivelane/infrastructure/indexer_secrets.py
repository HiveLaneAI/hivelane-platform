import json
import os
import secrets
import threading

from hivelane.errors import DomainError


class IndexerSecrets:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def _read(self):
        if not self.path.exists():
            return {}
        if self.path.stat().st_size > 1048576 or (
            os.name == "posix" and self.path.stat().st_mode & 0o077
        ):
            raise DomainError(503, "Indexer credentials unavailable")
        try:
            data = json.loads(self.path.read_text())
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, OSError):
            raise DomainError(503, "Indexer credentials unavailable") from None

    def get(self, key):
        with self.lock:
            return self._read().get(key)

    def put(self, key, value):
        with self.lock:
            values = self._read()
            values[key] = value
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + "." + secrets.token_hex(8) + ".tmp")
            try:
                fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as stream:
                    json.dump(values, stream)
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
