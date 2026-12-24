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
        owner.app.state.oauth.revoke_token(token)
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
