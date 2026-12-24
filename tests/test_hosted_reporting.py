"""Recover owner decisions when a host runs in the background without publishing its reply."""

import pytest
from test_hosted import ROOT, act, until, workspace
from test_hosted_budgets import authorize, follow
from test_mcp_hosted_orders import buyers as buyers
from test_mcp_hosted_orders import decide
from test_mcp_http import BASE
from test_mcp_http import hosted as hosted


def revisions(db):
    with db.connect() as c:
        return dict(c.execute("SELECT account_id,revision FROM hosted_updates"))


def test_recover_review_without_replaying_a_message(buyers):
    owner, seller, stranger, token, _, call, connect, db = buyers
    job = authorize(buyers, 1)
    path = ROOT + "/tasks/" + job
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    call(token, "prepare_hosted_message", **follow(q, "respond"))
    delivery = until(owner, job, "delivered")
    before = revisions(db)
    params = follow(delivery, "over")
    pending = call(token, "prepare_hosted_message", **params)
    rid = pending["request_id"]
    assert pending["task_url"] == BASE + "/app#jobs/" + job
    assert pending["budget"] == delivery["budget"]
    assert pending["paused_reason"] == "limit_reached"
    assert "confirmation_url" in pending["next_step"]
    assert "final" in pending["next_step"]
    current = revisions(db)
    account = delivery["account_id"]
    assert current == {**before, account: before[account] + 1}
    assert call(token, "prepare_hosted_message", **params) == pending
    assert revisions(db) == current

    data = call(token, "hosted_task", task_id=job)
    assert data == owner.get(path).json()
    assert data["task_url"] == pending["task_url"]
    assert data["version"] == delivery["version"] and data["messages"] == delivery["messages"]
    assert data["pending_reviews"] == [
        dict(
            request_id=rid,
            action="revise",
            expires_at=pending["expires_at"],
            confirmation_url=pending["confirmation_url"],
        )
    ]
    assert params["body"] not in str(data["pending_reviews"])
    assert rid not in seller.get(path).text
    assert stranger.get(path).status_code == 404
    other = connect(purpose="requester")
    call(other, "identity")
    call(other, "hosted_task", denied=True, task_id=job)
    call(other, "hosted_request_status", denied=True, request_id=rid)
    assert decide(owner, pending, "reject").json()["status"] == "rejected"
    assert not call(token, "hosted_task", task_id=job).get("pending_reviews")
    assert revisions(db) == {**current, account: current[account] + 1}
    assert workspace(owner)["wallet"]["available"] == 99
    assert not workspace(owner)["wallet"]["held"]


@pytest.mark.parametrize("reason", ["expire", "advance", "revoke", "unreadable"])
def test_only_executable_drafts_have_recovery_links(buyers, reason):
    owner, seller, _, token, _, call, _, db = buyers
    job = authorize(buyers)
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    a, b = [
        call(token, "prepare_hosted_message", **{**follow(q, key), "use_budget": False})
        for key in ("one", "two")
    ]

    def links():
        task = owner.get(ROOT + "/tasks/" + job).json()
        if reason != "revoke":
            assert task == call(token, "hosted_task", task_id=job)
        return {r["request_id"] for r in task.get("pending_reviews", [])}

    assert links() == {a["request_id"], b["request_id"]}
    if reason == "advance":
        assert decide(owner, b).json()["status"] == "approved"
        until(owner, job, "delivered")
        assert not links()
    elif reason == "revoke":
        v = revisions(db)
        owner.app.state.oauth.revoke_token(token)
        account = q["account_id"]
        assert revisions(db) == {**v, account: v[account] + 1}
        assert not links()
    else:
        with db.connect() as c:
            if reason == "expire":
                c.execute("UPDATE hosted_requests SET expires_at=0 WHERE id=?", (a["request_id"],))
            else:
                c.execute("UPDATE hosted_requests SET sealed=x'00' WHERE id=?", (a["request_id"],))
        assert links() == {b["request_id"]}
    if reason != "revoke":
        status = call(token, "hosted_request_status", request_id=a["request_id"])
        assert "confirmation_url" not in status
        assert not status["actionable"]


@pytest.mark.parametrize("enforce", [False, True])
def test_runtime_outage_is_reversible_without_exposing_the_draft(buyers, monkeypatch, enforce):
    owner, seller, stranger, token, _, call, _, db = buyers
    job = authorize(buyers)
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    params = {**follow(q, "pause"), "use_budget": False}
    a = call(token, "prepare_hosted_message", **params)
    assert a["actionable"]
    link = ROOT + "/requests/" + a["request_id"]
    with monkeypatch.context() as mp:
        service = owner.app.state.hosted
        mp.setattr(service, "runtimes", dict(kiro=True, local=False))
        mp.setattr(service, "runtime", "kiro")
        for p in (params, {**follow(q, "new"), "use_budget": False}):
            receipt = call(token, "prepare_hosted_message", **p)
            assert receipt["status"] == "pending" and not receipt["actionable"]
            assert receipt["unavailable_reason"] == "runtime_unavailable"
            assert "confirmation_url" not in receipt
        assert "pending_reviews" not in call(token, "hosted_task", task_id=job)
        assert owner.get(link).status_code == decide(owner, a).status_code == 503
        assert stranger.get(link).status_code == 404
    monkeypatch.setattr(service, "check_fleet", enforce)
    later = ROOT + "/requests/" + receipt["request_id"]
    assert decide(owner, receipt).status_code == 409
    # A repeated POST cannot substitute for the owner opening the new quote.
    assert decide(owner, receipt).status_code == 409
    deferred = owner.get(later).json()
    assert deferred["status"] == "pending" and deferred["runtime"] == service.labels
    assert call(token, "hosted_request_status", request_id=receipt["request_id"])["actionable"]
    assert owner.get(link).json()["status"] == "pending"
    assert call(token, "prepare_hosted_message", **params)["actionable"]
    assert decide(owner, receipt).json()["status"] == "approved"


def test_task_snapshot_review_and_consent_history(buyers):
    owner, seller, stranger, token, _, call, _, db = buyers
    job = authorize(buyers)
    path = ROOT + "/tasks/" + job
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    for _ in range(2):
        call(token, "prepare_hosted_message", **follow(q, "reply"))
    task = until(owner, job, "delivered")
    snapshot = owner.get(path + "/snapshot").json()
    assert snapshot["task"] == task == call(token, "hosted_task", task_id=job)
    assert snapshot["wallet"] == {"available": 99}
    assert snapshot["revision"] == workspace(owner)["revision"]
    assert task["eligible_for_service_review"] and not task["can_review_via_agent"]
    assert "budget" not in seller.get(path + "/snapshot").json()["task"]
    assert stranger.get(path + "/snapshot").status_code == 404
    finished = act(owner, job, "accept").json()
    assert finished == call(token, "hosted_task", task_id=job)
    assert finished["can_review_via_agent"]
    with db.connect() as c:
        rows = c.execute(
            "SELECT source,budget_revision FROM hosted_decisions WHERE task_id=? ORDER BY id",
            (job,),
        )
        assert [tuple(r) for r in rows] == [("owner", 1), ("automatic", 1)]


def test_agent_review_requires_a_live_original_connection(buyers):
    owner, seller, _, token, _, call, connect, db = buyers
    job = authorize(buyers)
    act(seller, job, "approve").raise_for_status()
    question = until(owner, job, "needs_input")
    call(token, "prepare_hosted_message", **follow(question, "answer"))
    until(owner, job, "delivered")
    act(owner, job, "accept").raise_for_status()
    path = ROOT + "/tasks/" + job
    assert owner.get(path).json()["can_review_via_agent"]
    # A separate, fully authorised client cannot take over this task.
    call(connect(purpose="requester"), "identity")
    with db.connect() as c:
        grant = c.execute(
            "SELECT grant_id FROM hosted_requests WHERE task_id=? AND action='request'", (job,)
        ).fetchone()[0]
        c.execute(
            "UPDATE oauth_tokens SET expires_at=0 WHERE grant_id=? AND kind='access'", (grant,)
        )
    # Refresh is still possible on the original grant.
    assert owner.get(path).json()["can_review_via_agent"]
    full = '["hivelane:discover","hivelane:messages"]'
    for scopes, used, expires in (
        ('["hivelane:discover"]', None, 1e12),
        (full, 1, 1e12),
        (full, None, 0),
    ):
        with db.connect() as c:
            c.execute(
                "UPDATE oauth_tokens SET scopes=?,consumed_at=?,expires_at=?"
                " WHERE grant_id=? AND kind='refresh'",
                (scopes, used, expires, grant),
            )
        task = owner.get(path).json()
        assert task["eligible_for_service_review"]
        assert not task["can_review_via_agent"]
        assert task["agent_review_blocked_by"] == "connection_unavailable"


def test_indexed_task_and_rate_windows_and_bounded_cleanup(tmp_path):
    from hivelane.db import Database
    from hivelane.infrastructure.rate_limits import rate_limit

    db = Database(tmp_path / "quota.db")
    db.initialize()
    with db.connect() as c:
        c.executemany("INSERT INTO oauth_limits VALUES(?,0,1)", [(str(i),) for i in range(300)])
        for query, index in [
            (
                "SELECT rowid FROM oauth_limits WHERE window<1 ORDER BY window LIMIT 128",
                "oauth_limit_expiry",
            ),
            (
                "SELECT id FROM hosted_requests WHERE task_id='a' AND status='pending' "
                "AND expires_at>1 ORDER BY expires_at DESC,id",
                "hosted_pending_by_task",
            ),
        ]:
            plan = [r[3] for r in c.execute("EXPLAIN QUERY PLAN " + query)]
            assert any(index in step for step in plan)
            assert not any("TEMP B-TREE" in step for step in plan)
    rate_limit(db, "new", 1, 60)
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM oauth_limits WHERE window=0").fetchone()[0] == 172
