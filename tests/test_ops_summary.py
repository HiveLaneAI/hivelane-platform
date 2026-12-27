"""Production API boundaries. The operator integration test exercises populated snapshots."""

import json
import sqlite3
import time
from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.main import create_app

ROOT = "/api/admin/ops"


def register(app, name):
    client = TestClient(
        app, base_url="https://hivelane.test", headers={"X-Hivelane-Client": "browser"}
    )
    data = {"username": name, "password": str(uuid4())}
    assert client.post("/api/auth/register/password", json=data).status_code == 201
    client.headers["X-Hivelane-Account"] = client.get("/api/me").json()["account_id"]
    return client


@pytest.fixture
def system(tmp_path):
    app = create_app(
        Settings(
            data_dir=tmp_path / "app",
            password_signup_enabled=True,
            ops_dir=tmp_path,
        )
    )
    with TestClient(app):
        admin = register(app, "supervisor")
        app.state.settings = replace(app.state.settings, admin_users=("supervisor",))
        yield app, admin, register(app, "example")


def test_scope(system):
    app, admin, user = system
    for resource in ("summary", "growth", "usage", "projects"):
        url = ROOT + "/" + resource
        assert TestClient(app).get(url).status_code == 401
        assert user.get(url).status_code == 403
        assert admin.get(url, headers={"X-Hivelane-Account": "other"}).status_code == 409
        response = admin.get(url)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert "supervisor" not in response.text and "example" not in response.text
    for suffix in (
        "summary?days=0",
        "summary?days=9999",
        "growth?segment=unknown",
        "usage?group_by=invalid",
        "usage?limit=5000",
    ):
        assert admin.get(ROOT + "/" + suffix).status_code == 422
    data = admin.get(ROOT + "/summary").json()
    assert data["growth"]["registrations"] == 0 and data["segment"] == "external"
    assert data["accounts"]["pending"]["open"] == 2
    assert data["usage"]["status"] == "missing"
    assert data["usage"]["total"] is None
    assert data["credits"]["settled_turns"] == 0
    assert admin.get(ROOT + "/growth?segment=all").json()["growth"]["registrations"] == 2


def test_optional_views_fail_closed(system, tmp_path):
    _, admin, _ = system
    assert admin.get(ROOT + "/projects").json()["status"] == "missing"
    (tmp_path / "projects.json").write_text('{"owner":"SECRET"}')
    (tmp_path / "usage.db").write_bytes(b"SECRET malformed database")
    for resource in ("usage", "projects"):
        response = admin.get(ROOT + "/" + resource)
        assert response.json()["status"] == "unavailable"
        assert "SECRET" not in response.text and str(tmp_path) not in response.text


def test_project_fields_are_allowlisted(system, tmp_path):
    _, admin, _ = system
    now = time.time()
    (tmp_path / "projects.json").write_text(
        json.dumps(
            dict(
                version=1,
                as_of=now,
                pm={
                    "status": "ok",
                    "proposals": 2,
                    "by_state": {"doing": 1, "done": 1},
                    "labels": ["SECRET"],
                },
                github={
                    "status": "partial",
                    "captured_at": now - 4000,
                    "observed_totals": {"open_prs": 1},
                    "default_branch_ci": {"passed": 1},
                    "private": "SECRET",
                },
            )
        )
    )
    resp = admin.get(ROOT + "/projects")
    assert "SECRET" not in resp.text
    assert resp.json()["github"]["stale"] and resp.json()["pm"]["by_state"]["doing"] == 1


def test_read_projection(system, tmp_path):
    _, admin, _ = system
    db = sqlite3.connect(tmp_path / "usage.db")
    now = time.time()
    with db:
        db.executescript("""CREATE TABLE snapshot(version INTEGER, captured_at REAL);
            CREATE TABLE usage(turn_id,started_at,model,status,usage_source,failure_code,
            input_tokens,output_tokens,total_tokens,cached_tokens,reasoning_tokens,
            estimated_nanos,currency,cost_nanos,receipt_state);
            CREATE TABLE bills(day,model,input_tokens,output_tokens,cached_tokens,
            amount_nanos,currency,checked_at);""")
        db.execute("INSERT INTO snapshot VALUES(1,?)", (now - 3800,))
        db.executemany(
            """INSERT INTO usage VALUES (?,?, 'model','rejected','provider',
            'invalid_json',90,10,100,0,NULL,300,?,?, 'both_distinct')""",
            [("unmatched", now - 4000, "CNY", 450), (None, now - 3900, None, None)],
        )
    db.close()
    usage = admin.get(ROOT + "/usage?days=7&group_by=model").json()
    assert usage["status"] == "stale"
    assert usage["groups"][0]["key"] == "model"
    assert usage["total"]["calls"] == usage["unattributed_calls"] == 2
    assert usage["total"]["total_tokens"] == 200
    assert usage["total"]["settled_nanos_by_currency"] == {"CNY": 450}
    assert usage["total"]["actual_cost_nanos"] is None
    assert usage["total"]["failure_reasons"] == {"invalid_json": 2}
    assert usage["total"]["estimated_cny_nanos"] == 600
