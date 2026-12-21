import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.db import Database
from hivelane.main import create_app


def test_startup_creates_database_and_health_check_succeeds(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    application = create_app(settings)
    assert not settings.data_dir.exists()

    with TestClient(application) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "service": "hivelane", "database": "ok"}
        assert settings.database_path.is_file()


def test_missing_database_is_unavailable_and_not_recreated(tmp_path):
    settings = Settings(data_dir=tmp_path / "private-data")
    with TestClient(create_app(settings)) as client:
        settings.database_path.unlink()
        response = client.get("/health")
        assert response.status_code == 503
        assert response.json()["database"] == "unavailable"
        assert str(tmp_path) not in response.text
        assert not settings.database_path.exists()


def test_runtime_connection_cannot_recreate_a_missing_database(tmp_path):
    database = Database(tmp_path / "private #1" / "hivelane.sqlite3")
    database.initialize()
    database.path.unlink()

    # Exercise the same connection as a maintenance worker, without a scheduling race.
    with pytest.raises(sqlite3.OperationalError), database.connect():
        pass
    assert not database.path.exists()


def test_repeated_initialization_preserves_existing_records(tmp_path):
    database = Database(tmp_path / "hivelane.sqlite3")
    database.initialize()
    with closing(sqlite3.connect(database.path)) as connection, connection:
        connection.execute("INSERT INTO schema_metadata VALUES ('marker', 'preserve-me')")
    database.initialize()
    with closing(sqlite3.connect(database.path)) as connection:
        assert connection.execute(
            "SELECT value FROM schema_metadata WHERE key = 'marker'"
        ).fetchone() == ("preserve-me",)
    database.check()


def test_environment_configuration_does_not_load_dotenv(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("HIVELANE_DATA_DIR=do-not-load\n")
    monkeypatch.delenv("HIVELANE_DATA_DIR", raising=False)
    assert Settings.from_environment().data_dir == tmp_path / ".local"

    monkeypatch.setenv("HIVELANE_DATA_DIR", "custom-data")
    assert Settings.from_environment().data_dir == tmp_path / "custom-data"
