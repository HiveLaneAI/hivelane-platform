import hashlib
import os
import re
from uuid import uuid4

from hivelane.errors import DomainError

MAX_FILE_BYTES = 100_000_000
FILE_CHUNK_BYTES = 1024 * 1024


class AttachmentFiles:
    """Immutable private files. Client filenames never determine a storage path."""

    def __init__(self, directory):
        self.directory = directory

    def path(self, key):
        if not re.fullmatch(r"[a-f0-9]{32}", key):
            raise DomainError(503, "Attachment storage is unavailable")
        return self.directory / key

    def stage(self, source):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = uuid4().hex
        final = self.path(key)
        partial = final.with_suffix(".partial")
        size = 0
        digest = hashlib.sha256()
        try:
            descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as target:
                while chunk := source.read(FILE_CHUNK_BYTES):
                    size += len(chunk)
                    if size > MAX_FILE_BYTES:
                        raise DomainError(413, "Files must contain 1 byte to 100 MB")
                    digest.update(chunk)
                    target.write(chunk)
                if not size:
                    raise DomainError(413, "Files must contain 1 byte to 100 MB")
                target.flush()
                os.fsync(target.fileno())
            os.replace(partial, final)
            if os.name == "posix":
                descriptor = os.open(self.directory, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            return {"storage_key": key, "size_bytes": size, "sha256": digest.hexdigest()}
        except BaseException:
            partial.unlink(missing_ok=True)
            final.unlink(missing_ok=True)
            raise
