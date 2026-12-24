import sqlite3

import pytest
from conftest import start_conversation
from test_attachments import upload

from hivelane.infrastructure import backups


def test_snapshot_contains_private_files_and_original_rows(pilot, tmp_path):
    client, people, database = pilot
    conversation = start_conversation(client, people)
    assert upload(client, people, conversation).status_code == 200
    target = tmp_path / "backup"
    manifest = backups.create_backup(database.path, target)
    assert backups.verify_backup(target) == manifest
    assert manifest["tables"]["messages"]["rows"] == 2
    assert len(manifest["files"]) == 1
    assert (target / "attachments" / manifest["files"][0]["key"]).read_bytes() == b"value\n17\n23\n"
    with sqlite3.connect(database.path) as c:
        assert backups.table_fingerprints(c) == manifest["tables"]
    with pytest.raises(FileExistsError):
        backups.create_backup(database.path, target)


def test_incomplete_database_copy_is_never_promoted_or_eligible(pilot, tmp_path, monkeypatch):
    _, _, database = pilot
    target = tmp_path / "failed"

    def failed_copy(source, destination):
        sqlite3.connect(destination).close()  # The exact incomplete-file failure mode.
        raise sqlite3.OperationalError("synthetic interruption")

    monkeypatch.setattr(backups, "copy_database", failed_copy)
    with pytest.raises(sqlite3.OperationalError):
        backups.create_backup(database.path, target)
    assert not (target / "manifest.json").exists()
    assert not (target / "hivelane.sqlite3").exists()
    with pytest.raises(FileNotFoundError):
        backups.verify_backup(target)
    with database.connect() as c:
        assert c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 3


def test_missing_source_never_creates_an_empty_database(tmp_path):
    source = tmp_path / "missing.sqlite3"
    with pytest.raises(FileNotFoundError):
        backups.create_backup(source, tmp_path / "backup")
    assert not source.exists()


def test_snapshot_detects_missing_or_tampered_files(pilot, tmp_path):
    client, people, database = pilot
    conversation = start_conversation(client, people)
    upload(client, people, conversation)
    target = tmp_path / "backup"
    manifest = backups.create_backup(database.path, target)
    file = target / "attachments" / manifest["files"][0]["key"]
    file.write_bytes(b"changed")
    with pytest.raises(RuntimeError):
        backups.verify_backup(target)


def test_manifest_must_exactly_match_database_objects(pilot, tmp_path):
    import json

    client, people, database = pilot
    upload(client, people, start_conversation(client, people))
    dest = tmp_path / "snapshot"
    manifest = backups.create_backup(database.path, dest)
    files = manifest["files"]
    for changed in [files + files, [], [{**files[0], "size_bytes": 42}]]:
        (dest / "manifest.json").write_text(json.dumps({**manifest, "files": changed}))
        with pytest.raises(RuntimeError, match="inventory"):
            backups.verify_backup(dest)
    (dest / "attachments" / files[0]["key"]).unlink()
    (dest / "manifest.json").write_text(json.dumps({**manifest, "files": []}))
    with pytest.raises(RuntimeError, match="inventory"):
        backups.verify_backup(dest)


def test_immutable_verification_leaves_no_sidecars_and_refuses_unapplied_writes(tmp_path):
    from hivelane.db import Database

    source = Database(tmp_path / "synthetic.sqlite3")
    source.initialize()
    target = tmp_path / "backup"
    manifest = backups.create_backup(source.path, target)
    before = {p.name: backups.file_digest(p) for p in target.iterdir()}
    assert backups.verify_backup(target, immutable=True) == manifest
    assert {p.name: backups.file_digest(p) for p in target.iterdir()} == before
    for suffix in ("-wal", "-journal"):
        sidecar = target / ("hivelane.sqlite3" + suffix)
        sidecar.write_bytes(b"synthetic unapplied data")
        with pytest.raises(RuntimeError, match="journal"):
            backups.verify_backup(target, immutable=True)
        assert sidecar.read_bytes() == b"synthetic unapplied data"
        sidecar.unlink()
