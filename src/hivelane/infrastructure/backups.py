"""Verified snapshots of SQLite plus the immutable files referenced by that snapshot."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def quote_identifier(value):
    return '"' + value.replace('"', '""') + '"'


def table_fingerprints(connection, specification=None):
    if specification is None:
        names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            )
            if row[0] != "schema_metadata"
            and (not row[0].startswith("sqlite_") or row[0] == "sqlite_sequence")
        ]
    else:
        names = sorted(specification)
    result = {}
    for name in names:
        fields = connection.execute("PRAGMA table_info(" + quote_identifier(name) + ")").fetchall()
        columns = specification[name]["columns"] if specification else [row[1] for row in fields]
        primary = [row[1] for row in sorted(fields, key=lambda row: row[5]) if row[5]]
        selected = ",".join(quote_identifier(c) for c in columns)
        ordered = ",".join(quote_identifier(c) for c in (primary or columns))
        digest = hashlib.sha256()
        count = 0
        for row in connection.execute(
            "SELECT " + selected + " FROM " + quote_identifier(name) + " ORDER BY " + ordered
        ):
            digest.update(repr(tuple(row)).encode("utf-8"))
            digest.update(b"\n")
            count += 1
        result[name] = {"columns": columns, "rows": count, "sha256": digest.hexdigest()}
    return result


def copy_database(source, target):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        with closing(sqlite3.connect(target)) as dest:
            src.backup(dest)


def inventory(c, tables):
    if "attachments" not in tables or "storage_key" not in tables["attachments"]["columns"]:
        return []
    return [
        dict(zip(("key", "size_bytes", "sha256"), row, strict=True))
        for row in c.execute(
            "SELECT storage_key,size_bytes,sha256 FROM attachments "
            "WHERE storage_key IS NOT NULL ORDER BY storage_key"
        )
    ]


def create_backup(source: Path, destination: Path):
    if not source.is_file():
        raise FileNotFoundError("Source database does not exist")
    # Never reuse or overwrite a previous rollout's snapshot directory.
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    partial = destination / "hivelane.partial.sqlite3"
    final = destination / "hivelane.sqlite3"
    copy_database(source, partial)
    with closing(sqlite3.connect(partial)) as c:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Backup database integrity check failed")
        if c.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("Backup has invalid foreign keys")
        version = c.execute("SELECT value FROM schema_metadata WHERE key='version'").fetchone()[0]
        tables = table_fingerprints(c)
        files = inventory(c, tables)
    # Re-read the source only for validation when it is stopped by the caller.
    # Live snapshots use SQLite's backup transaction as their consistency boundary.
    for item in files:
        if not re.fullmatch(r"[a-f0-9]{32}", item["key"]):
            raise RuntimeError("Invalid attachment storage key")
        original = source.parent / "attachments" / item["key"]
        folder = destination / "attachments"
        folder.mkdir(mode=0o700, exist_ok=True)
        target = folder / item["key"]
        shutil.copyfile(original, target)
        target.chmod(0o600)
        if target.stat().st_size != item["size_bytes"] or file_digest(target) != item["sha256"]:
            raise RuntimeError("Backup attachment verification failed")
    os.replace(partial, final)
    manifest = {
        "format": "hivelane.backup.v1",
        "status": "complete",
        "schema": version,
        "database_sha256": file_digest(final),
        "tables": tables,
        "files": files,
    }
    pending = destination / "manifest.partial.json"
    descriptor = os.open(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(manifest, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, destination / "manifest.json")
    return manifest


@contextmanager
def read_snapshot(database: Path, *, immutable: bool = False):
    """Use immutable mode only for quiescent, self-contained copies without writers."""
    database = database.resolve(strict=True)
    uri = database.as_uri() + "?mode=ro"
    if immutable:
        # Ordinary read-only SQLite may create WAL sidecars. Immutable mode
        # avoids these writes but ignores journals, so reject unfinished copies.
        for suffix in ("-wal", "-journal"):
            try:
                info = database.with_name(database.name + suffix).lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_size:
                raise RuntimeError("Offline snapshot has a pending SQLite journal")
        uri += "&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as connection:
        yield connection


def verify_backup(directory: Path, *, immutable: bool = False):
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("format") != "hivelane.backup.v1" or manifest.get("status") != "complete":
        raise RuntimeError("Backup was not completed")
    database = directory / "hivelane.sqlite3"
    if file_digest(database) != manifest["database_sha256"]:
        raise RuntimeError("Backup database checksum mismatch")
    with read_snapshot(database, immutable=immutable) as c:
        if table_fingerprints(c) != manifest["tables"]:
            raise RuntimeError("Backup table verification failed")
        schema = c.execute("SELECT value FROM schema_metadata WHERE key='version'").fetchone()
        if not schema or schema[0] != manifest.get("schema"):
            raise RuntimeError("Backup schema mismatch")
        if inventory(c, manifest["tables"]) != manifest.get("files"):
            raise RuntimeError("Backup attachment inventory mismatch")
    for item in manifest["files"]:
        if not re.fullmatch(r"[a-f0-9]{32}", item["key"]):
            raise RuntimeError("Invalid attachment storage key")
        path = directory / "attachments" / item["key"]
        if path.stat().st_size != item["size_bytes"] or file_digest(path) != item["sha256"]:
            raise RuntimeError("Backup attachment checksum mismatch")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    arguments = parser.parse_args()
    create_backup(arguments.source, arguments.destination)
    verified = verify_backup(arguments.destination, immutable=True)
    print(
        json.dumps(
            {
                "verified": True,
                "schema": verified["schema"],
                "tables": len(verified["tables"]),
                "files": len(verified["files"]),
            }
        )
    )
