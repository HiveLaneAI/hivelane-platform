"""Production API boundaries. The operator integration test exercises populated snapshots."""

import json
import sqlite3
import time
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from hivelane.config import Settings
from hivelane.main import create_app
from hivelane.modules.ops import usage as metering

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
    now = time.time()
    projection(tmp_path, now - 3800)
    db = sqlite3.connect(tmp_path / "usage.db")
    with db:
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


def projection(path, at, calls=(), bills=()):
    """Add an operator-private field to verify that only explicit bill fields are returned."""
    db = sqlite3.connect(path / "usage.db")
    with db:
        db.executescript("""CREATE TABLE snapshot(version INTEGER, captured_at REAL);
            CREATE TABLE usage(turn_id,started_at,model,status,usage_source,failure_code,
            input_tokens,output_tokens,total_tokens,cached_tokens,reasoning_tokens,
            estimated_nanos,currency,cost_nanos,receipt_state);
            CREATE TABLE bills(day,model,input_tokens,output_tokens,cached_tokens,
            amount_nanos,currency,checked_at,operator_note);""")
        db.execute("INSERT INTO snapshot VALUES(1,?)", (at,))
        db.executemany(
            """INSERT INTO usage VALUES (NULL,?,?,'rejected',?,'invalid_json',
                NULL,NULL,?,NULL,NULL,NULL,?,?,'both_distinct')""",
            calls,
        )
        db.executemany(
            """INSERT INTO bills VALUES (?,?,90,10,0,?,?,?,'SECRET')""",
            bills,
        )
    db.close()


@pytest.mark.parametrize(
    "tokens,amount,unit,billed,token_gap,cost_gap",
    [
        (100, 0, "CNY", 0, 0, 0),
        (98, 90, "CNY", 91, 2, 1),
        (100, None, None, 90, 0, None),
        (100, 90, "USD", 90, 0, None),
        (None, 90, "CNY", 90, None, 0),
        (100, 0, "CNY", None, 0, None),
    ],
)
def test_daily_statement_evidence_is_independent_and_scoped(
    system, tmp_path, tokens, amount, unit, billed, token_gap, cost_gap
):
    _, admin, _ = system
    start = datetime.fromisoformat("2024-01-01T00:00:00+08:00").timestamp()
    source = "provider" if tokens is not None else "missing"
    projection(
        tmp_path,
        start + 87000,
        [
            (start + 3, "qwen3.8-max", source, tokens, unit, amount),
            (start + 4, "qwen3.8-max", "duplicate", None, None, None),
            (start + 6, "different", "provider", 700, "CNY", 700),
            (start + 86400, "qwen3.8-max", "provider", 700, "CNY", 700),
        ],
        [
            (
                "2024-01-01",
                "qwen3.8-max",
                billed,
                "CNY" if billed is not None else None,
                start + 86999,
            )
        ],
    )
    result = admin.get(ROOT + "/usage?days=1&through=2024-01-01")
    assert "SECRET" not in result.text
    (day,) = result.json()["supplier_days"]
    assert day["coverage"] == "observed_only"
    assert day["billed_minus_observed_tokens"] == token_gap
    assert day["billed_minus_settled_nanos"] == cost_gap
    assert day["tokens_match"] is (None if token_gap is None else token_gap == 0)
    assert day["cost_match"] is (None if cost_gap is None else cost_gap == 0)


def test_statement_requires_day_closed_when_snapshot_was_taken(system, tmp_path):
    _, admin, _ = system
    start = datetime.fromisoformat("2024-01-01T00:00:00+08:00").timestamp()
    projection(
        tmp_path,
        start + 43200,
        [(start + 3, "qwen3.8-max", "provider", 100, "CNY", 10)],
        [("2024-01-01", "qwen3.8-max", 10, "CNY", start + 40000)],
    )
    assert admin.get(ROOT + "/usage?days=1&through=2024-01-01").json()["supplier_days"] == []


def test_limit_bounds_group_allocations_without_affecting_overall_totals(
    system, tmp_path, monkeypatch
):
    _, admin, _ = system
    now = time.time()
    projection(
        tmp_path,
        now,
        [
            (now - 120, i, "provider", 20, "CNY", 3)
            for i in sorted([f"model-{i:03}" for i in range(100)] * 2, reverse=True)
        ],
    )
    created = []

    class CountingUsage(metering.Usage):
        def __init__(self):
            created.append(True)
            super().__init__()

    monkeypatch.setattr(metering, "Usage", CountingUsage)
    for offset in (0, 75, 99, 100):
        created.clear()
        result = admin.get(ROOT + f"/usage?group_by=model&offset={offset}&limit=2").json()
        assert len(created) <= 3
        assert result["total"]["calls"] == result["unattributed_calls"] == 200
        assert result["total"]["actual_cost_nanos"] == 600
        assert result["next_offset"] == (offset + 2 if offset + 2 < 100 else None)
        assert [g["key"] for g in result["groups"]] == [
            f"model-{n:03}" for n in range(offset, min(offset + 2, 100))
        ]
        assert all(g["calls"] == 2 for g in result["groups"])


def test_invalid_supplier_bill_omits_private_details(system, tmp_path):
    _, admin, _ = system
    checked = datetime.fromisoformat("2024-01-02T00:00:00+08:00").timestamp()
    projection(tmp_path, checked, bills=[("2024-01-01", "qwen3.8-max", -1, "CNY", checked)])
    result = admin.get(ROOT + "/usage?days=1&through=2024-01-01")
    assert result.json()["status"] == "unavailable" and "SECRET" not in result.text
