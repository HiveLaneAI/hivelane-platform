"""Real buyer OAuth calls, owner cookies and the same Skill task and credit ledger."""

from concurrent.futures import ThreadPoolExecutor

from test_hosted import ROOT, act, until, workspace
from test_mcp_hosted_orders import buyers as buyers
from test_mcp_hosted_orders import decide
from test_mcp_http import hosted as hosted

from hivelane.modules.hosted import runner


def cap(limit=3, version=0, automatic=True):
    return dict(limit=limit, version=version, automatic=automatic)


def authorize(buyers, limit=3):
    owner, _, _, token, brief, call, *_ = buyers
    draft = call(token, "prepare_hosted_request", **brief)
    path = ROOT + "/requests/" + draft["request_id"]
    suggestion = owner.get(path).json()["budget"]
    assert suggestion["limit"] == suggestion["remaining"] == 3
    assert suggestion["version"] == 0 and suggestion["automatic"]
    assert workspace(owner)["wallet"]["held"] == 0
    data = dict(action="approve", budget=cap(limit))
    receipt = owner.post(path, json=data).json()
    assert receipt["status"] == "approved"
    # A repeated decision cannot widen the original approval.
    assert owner.post(path, json={**data, "budget": cap(999)}).json()["budget"]["limit"] == limit
    assert workspace(owner)["wallet"]["held"] == 1
    return receipt["task_id"]


def follow(task, key, **kwargs):
    return dict(
        task_id=task["id"],
        version=task["version"],
        client_key=key,
        body="Please continue",
        action="reply" if task["status"] == "needs_input" else "revise",
        use_budget=True,
        **kwargs,
    )


def test_budget_order_question_revision_exhaustion_and_extension(buyers):
    owner, seller, _, token, _, call, _, db = buyers
    job = authorize(buyers, 1)
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    assert q["budget"]["remaining"] == 1 and q["budget"]["held"] == 0
    assert q == call(token, "hosted_task", task_id=job)
    assert "budget" not in seller.get(ROOT + "/tasks/" + job).json()
    reply = follow(q, "clarify")
    receipt = call(token, "prepare_hosted_message", **reply)
    assert receipt["status"] == "approved" and "confirmation_url" not in receipt
    delivery = until(owner, job, "delivered")
    assert delivery["budget"]["paused_reason"] == "limit_reached"
    assert workspace(owner)["wallet"]["available"] == 99
    assert call(token, "prepare_hosted_message", **reply)["request_id"] == receipt["request_id"]
    call(token, "prepare_hosted_message", denied=True, **{**reply, "use_budget": False})
    pending = call(token, "prepare_hosted_message", **follow(delivery, "revise"))
    assert pending["status"] == "pending" and pending["confirmation_url"]
    assert decide(owner, pending).status_code == 409
    assert act(owner, job, "revise", "Direct web retry").status_code == 409
    assert workspace(owner)["wallet"]["held"] == 0
    assert len(until(owner, job, "delivered")["messages"]) == 4
    path = ROOT + "/requests/" + pending["request_id"]
    payload = dict(action="approve", budget=cap(2, 1))
    assert owner.post(path, json=payload).json()["status"] == "approved"
    final = until(owner, job, "delivered")
    assert final["budget"]["remaining"] == 0
    assert final["budget"]["spent"] == 2
    assert len(final["messages"]) == 6
    assert workspace(owner)["wallet"]["available"] == 98
    with db.connect() as c:
        assert [
            r[0]
            for r in c.execute(
                "SELECT state FROM credit_turns WHERE reference=? ORDER BY created_at", (job,)
            )
        ] == ["released", "settled", "settled"]
    done = call(
        token,
        "hosted_task_action",
        task_id=job,
        action="accept",
        version=final["version"],
        client_key="accept",
    )
    assert done["budget"]["paused_reason"] == "closed"
    assert owner.put(ROOT + "/tasks/" + job + "/budget", json=cap(3, 2)).status_code == 409


def test_budget_requires_browser_and_is_private_to_original_grant(buyers):
    owner, seller, stranger, token, brief, call, connect, db = buyers
    draft = call(token, "prepare_hosted_request", **brief)
    path = ROOT + "/requests/" + draft["request_id"]
    for invalid in (0, True, 1.5, "3", 1000):
        assert owner.post(path, json=dict(action="approve", budget=cap(invalid))).status_code == 422
    assert owner.post(path, json=dict(action="approve", budget=cap(3, 1))).status_code == 409
    assert workspace(owner)["wallet"]["held"] == 0
    job = authorize(buyers)
    task = ROOT + "/tasks/" + job
    edit = task + "/budget"
    assert owner.get(task).json()["budget"]["remaining"] == 2
    assert workspace(owner)["wallet"]["available"] == 99
    for user in (seller, stranger):
        assert user.put(edit, json=cap(4, 1)).status_code == 404
    assert owner.put(
        edit, json=cap(4, 1), headers={"Authorization": "Bearer " + token}
    ).status_code in (401, 403, 409)
    assert (
        owner.put(
            edit,
            json=cap(4, 1),
            headers={"X-Hivelane-Account": seller.headers["X-Hivelane-Account"]},
        ).status_code
        == 409
    )
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    params = follow(q, "follow")
    other = connect()
    call(other, "identity")
    call(other, "prepare_hosted_message", denied=True, **params)
    call(
        token,
        "prepare_hosted_message",
        denied=True,
        **{**params, "task_id": "00000000-0000-0000-0000-000000000000"},
    )
    off = owner.put(edit, json=cap(3, 1, False)).json()
    assert off["budget"]["paused_reason"] == "disabled"
    assert owner.put(edit, json=cap(4, 1)).status_code == 409
    pending = call(token, "prepare_hosted_message", **params)
    assert pending["status"] == "pending" and pending["paused_reason"] == "disabled"
    assert workspace(owner)["wallet"]["held"] == 0
    owner.app.state.oauth.revoke_token(token)
    assert decide(owner, pending).json()["status"] == "rejected"
    assert owner.get(task).json()["budget"]["paused_reason"] == "revoked"
    assert owner.put(edit, json=cap(5, 2)).status_code == 409
    assert owner.put(edit, json=cap(1, 2, False)).status_code == 200
    assert act(owner, job, "cancel").status_code == 200
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM hosted_tasks").fetchone()[0] == 1


def test_budget_auto_retry_and_stale_concurrent_message(buyers):
    owner, seller, _, token, _, call, _, db = buyers
    job = authorize(buyers)
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    msg = follow(q, "repeat")

    def send(_):
        return call(token, "prepare_hosted_message", **msg)["request_id"]

    with ThreadPoolExecutor(3) as pool:
        assert len(set(pool.map(send, range(3)))) == 1
    call(token, "prepare_hosted_message", denied=True, **follow(q, "late"))
    delivery = until(owner, job, "delivered")
    assert len(delivery["messages"]) == 4
    assert delivery["budget"]["spent"] == 1 and delivery["budget"]["remaining"] == 2

    # A manual revision and an automated revision compete for the same task version.
    def direct():
        return act(owner, job, "revise", "Web revision", version=delivery["version"]).status_code

    def delegated():
        from hivelane.errors import DomainError
        from hivelane.modules.hosted import requests
        from hivelane.modules.hosted.commands import Message

        with db.connect() as c:
            grant = c.execute(
                "SELECT * FROM oauth_grants WHERE id=(SELECT grant_id "
                "FROM hosted_requests WHERE task_id=? AND action='request')",
                (job,),
            ).fetchone()
        buyer = requests.Buyer(grant["account_id"], grant["agent_id"], grant["id"])
        cmd = Message(
            client_key="parallel", body="MCP revision", version=delivery["version"], action="revise"
        )
        try:
            r = requests.prepare(owner.app.state.hosted, buyer, job, cmd, use_budget=True)
            assert r["status"] == "approved"
            return 200
        except DomainError as error:
            assert "task changed" in str(error).lower()
            return 409

    assert owner.put(ROOT + "/tasks/" + job + "/budget", json=cap(2, 1)).status_code == 200
    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(f) for f in (direct, delegated)]
        assert sorted(r.result() for r in results) == [200, 409]
    done = until(owner, job, "delivered")
    assert len(done["messages"]) == 6 and done["billing"]["spent"] == 2
    assert owner.put(ROOT + "/tasks/" + job + "/budget", json=cap(1, 2)).status_code == 409
    assert (
        owner.put(ROOT + "/tasks/" + job + "/budget", json=cap(5, 2)).json()["budget"]["remaining"]
        == 3
    )
    with db.connect() as c:
        history = c.execute(
            "SELECT budget_revision,ceiling FROM hosted_decisions "
            "WHERE source='budget' AND task_id=? ORDER BY id",
            (job,),
        )
        assert [tuple(r) for r in history] == [(2, 2), (3, 5)]
        assert (
            c.execute("SELECT count(*) FROM credit_turns WHERE state='settled'").fetchone()[0] == 2
        )


def test_budget_clarification_loop_needs_owner_after_three_questions(buyers, monkeypatch):
    owner, seller, _, token, _, call, *_ = buyers
    questions = iter(["Which color?", "What size?", "What paper?", "When?"])
    monkeypatch.setattr(runner, "generate", lambda *args: ("question", next(questions)))
    job = authorize(buyers)
    act(seller, job, "approve").raise_for_status()
    for i in range(3):
        q = until(owner, job, "needs_input")
        assert q["billing"]["spent"] == q["billing"]["held"] == 0
        res = call(token, "prepare_hosted_message", **follow(q, "answer-" + str(i)))
        if i < 2:
            assert res["status"] == "approved"
    assert res["status"] == "pending" and res["paused_reason"] == "question_limit"
    assert len(until(owner, job, "needs_input")["messages"]) == 6
    assert workspace(owner)["wallet"]["available"] == 100
    assert decide(owner, res).json()["status"] == "approved"
    assert until(owner, job, "needs_input")["budget"]["paused_reason"] is None
    assert workspace(owner)["wallet"]["available"] == 100


def test_budget_old_consent_never_grants_automatic_spend(buyers):
    owner, seller, _, token, brief, call, *_ = buyers
    draft = call(token, "prepare_hosted_request", **brief)
    job = decide(owner, draft).json()["task_id"]
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    assert "budget" not in q
    assert owner.put(ROOT + "/tasks/" + job + "/budget", json=cap()).status_code == 404
    pending = call(token, "prepare_hosted_message", **follow(q, "manual"))
    assert pending["status"] == "pending" and pending["confirmation_url"]
    assert workspace(owner)["wallet"]["held"] == 0


def test_budget_changed_terms_and_insufficient_funds_pause(buyers, monkeypatch):
    from hivelane.modules.commerce import turns

    owner, seller, _, token, _, call, *_ = buyers
    job = authorize(buyers)
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    with monkeypatch.context() as patch:
        patch.setattr(owner.app.state.hosted, "labels", {"model": "Other", "harness": "New"})
        review = call(token, "prepare_hosted_message", **follow(q, "changed"))
        assert review["status"] == "pending" and review["paused_reason"] == "terms_changed"
    with monkeypatch.context() as patch:
        balance = turns._balance
        patch.setattr(turns, "_balance", lambda c, o: {**balance(c, o), "available": 90})
        draft = call(token, "prepare_hosted_message", **follow(q, "short"))
        assert draft["status"] == "pending" and draft["paused_reason"] == "insufficient_balance"
        assert (
            call(token, "hosted_task", task_id=job)["budget"]["paused_reason"]
            == "insufficient_balance"
        )
        assert (
            owner.get(ROOT + "/requests/" + draft["request_id"]).json()["budget"]["paused_reason"]
            == "insufficient_balance"
        )
        assert decide(owner, draft).status_code >= 400
    assert workspace(owner)["wallet"]["held"] == 0
    # A restored balance never turns a replay into an automatic send.
    assert call(token, "prepare_hosted_message", **follow(q, "short"))["status"] == "pending"
    assert decide(owner, draft).json()["status"] == "approved"
    assert until(owner, job, "delivered")["budget"]["spent"] == 1


def test_budget_failed_revision_pauses_until_manual_retry(buyers, monkeypatch):
    owner, seller, _, token, _, call, *_ = buyers
    job = authorize(buyers)
    act(seller, job, "approve").raise_for_status()
    q = until(owner, job, "needs_input")
    call(token, "prepare_hosted_message", **follow(q, "answer-initial"))
    first = until(owner, job, "delivered")
    with monkeypatch.context() as patch:
        patch.setattr(runner, "generate", lambda *args: ("error", ""))
        call(token, "prepare_hosted_message", **follow(first, "revision"))
        failed = until(owner, job, "delivered")
    assert failed["budget"]["spent"] == 1 and failed["budget"]["held"] == 0
    assert failed["budget"]["paused_reason"] == "revision_failed"
    draft = call(token, "prepare_hosted_message", **follow(failed, "after-error"))
    assert draft["status"] == "pending" and draft["paused_reason"] == "revision_failed"
    assert workspace(owner)["wallet"]["available"] == 99
    assert decide(owner, draft).json()["status"] == "approved"
    final = until(owner, job, "delivered")
    assert final["budget"]["paused_reason"] is None and final["budget"]["spent"] == 2
