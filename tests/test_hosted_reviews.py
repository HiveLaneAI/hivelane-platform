"""Hosted reputation follows the Skill, not its author or assigned Worker."""

import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_hosted import OFFER, ROOT, act, order, publish, signup, until, workspace
from test_hosted import market as market


def _listing(client, skill):
    services = client.get(ROOT + "/directory").json()["services"]
    return next(row for row in services if row["id"] == skill)


def _delivered(market, buyer, skill):
    author, _, _, replies = market
    replies.append(json.dumps(dict(type="delivery", body="Reuse a unique order key.")))
    job = order(buyer, skill).json()["id"]
    assert act(author, job, "approve").is_success
    until(buyer, job, "delivered")
    return job


def _assert_rating(details, average, total, positives, rate):
    profile = details["specialist"]
    assert profile["rating"] == average
    assert profile["review_count"] == total
    assert profile["positive_count"] == positives
    assert profile["positive_rate"] == rate


def test_verified_reviews_are_private_to_write_and_scoped_to_one_skill(market):
    author, first, _, _ = market
    guest = TestClient(author.app)
    second = signup(author.app, "another")
    skill, sibling = publish(author), publish(author)
    review = f"{ROOT}/skills/{skill}/review"
    public = f"{ROOT}/directory/{skill}/reviews"
    five = dict(stars=5, comment="Useful details")
    three = dict(stars=3, comment="Some gaps")
    assert guest.put(review, json=five).status_code == 401
    for client in (author, first):
        assert client.put(review, json=five).status_code == 403
    _assert_rating(guest.get(public).json(), None, 0, 0, None)
    for buyer in (first, second):
        job = _delivered(market, buyer, skill)
        assert act(buyer, job, "accept").is_success
        assert buyer.get(review + "s").json()["can_review"]
        assert buyer.put(f"{ROOT}/skills/{sibling}/review", json=five).status_code == 403
    wallets = [workspace(client)["wallet"] for client in (author, first, second)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda data: first.put(review, json=data), [five, five]))
    assert all(response.is_success for response in results)
    assert results[0].json() == results[1].json()
    assert second.delete(review).status_code == 403
    assert second.put(review, json=three).is_success
    for client in (author, first, second):
        _assert_rating(client.get(review + "s").json(), 4, 2, 1, 50)
    _assert_rating(_listing(guest, sibling), None, 0, 0, None)
    assert _listing(guest, sibling)["accepted_count"] == 0
    _assert_rating(_listing(guest, skill), 4, 2, 1, 50)
    assert _listing(guest, skill)["accepted_count"] == 2
    public_response = guest.get(public)
    assert public_response.headers["cache-control"] == "no-store"
    data = public_response.json()
    assert not data["can_review"] and data["my_review"] is None
    assert data["specialist"] == _listing(guest, skill)["specialist"]
    assert (
        "worker_id" not in public_response.text and "unique order key" not in public_response.text
    )
    assert [r["comment"] for r in data["reviews"]] == ["Some gaps", "Useful details"]
    assert all(set(r) == {"stars", "comment", "updated_at"} for r in data["reviews"])
    assert first.get(review + "s?limit=1").json()["my_review"]["stars"] == 5
    for sort, stars in (("highest", 5), ("lowest", 3)):
        url = public + f"?limit=1&sort={sort}"
        assert guest.get(url).json()["reviews"][0]["stars"] == stars
        assert guest.get(url + "&offset=1").json()["reviews"][0]["stars"] == 8 - stars
    for invalid in ("sort=other", "offset=-1", "limit=0"):
        assert guest.get(public + "?" + invalid).status_code == 422
    for invalid in (dict(stars=0), dict(stars=True), dict(stars=6), dict(**five, reviewer="x")):
        assert first.put(review, json=invalid).status_code == 422
    updated = dict(stars=4, comment="Edited")
    edited = second.put(review, json=updated).json()
    _assert_rating(edited, 4.5, 2, 2, 100)
    assert second.put(review, json=updated).json() == edited
    _assert_rating(second.delete(review).json(), 5, 1, 1, 100)
    assert first.get(review + "s").json()["my_review"]["comment"] == five["comment"]
    assert [workspace(client)["wallet"] for client in (author, first, second)] == wallets


def test_review_access_rechecked_and_withdrawal_survives_scope_changes(market, monkeypatch):
    author, buyer, _, _ = market
    skill = publish(author)
    path = f"{ROOT}/skills/{skill}"
    review = path + "/review"
    guest = TestClient(author.app)
    public = f"{ROOT}/directory/{skill}/reviews"
    job = _delivered(market, buyer, skill)
    task = f"{ROOT}/tasks/{job}"
    assert buyer.put(review, json=dict(stars=4)).is_success
    assert buyer.get(task).json()["can_review"]
    assert author.put(path, json={**OFFER, "audience": "friends"}).is_success
    assert guest.get(public).status_code == 404
    assert buyer.get(review + "s").status_code == 404
    assert buyer.put(review, json=dict(stars=1)).status_code == 404
    hidden = buyer.get(task).json()
    assert hidden["has_review"] and not hidden["can_review"]
    assert hidden["eligible_for_service_review"] and not hidden["can_review_via_agent"]
    assert buyer.delete(review).json() == {"deleted": True}
    assert not buyer.get(task).json()["has_review"]
    assert buyer.delete(review).status_code == 404
    assert author.put(path, json={**OFFER, "audience": "everyone"}).is_success
    _assert_rating(guest.get(public).json(), None, 0, 0, None)
    assert _listing(guest, skill)["accepted_count"] == 1
    with monkeypatch.context() as patch:
        patch.setattr(author.app.state.hosted, "runtimes", dict(kiro=True, local=False))
        inactive = buyer.get(task).json()
        assert inactive["eligible_for_service_review"] and not inactive["can_review"]
    assert author.put(path, json={**OFFER, "status": "paused"}).is_success
    paused = buyer.get(task).json()
    assert paused["eligible_for_service_review"] and not paused["can_review"]
    assert guest.get(public).status_code == 404
    assert buyer.get(review + "s").status_code == 404


def test_acceptance_counts_tasks_not_messages_receipts_or_deliveries(market):
    author, buyer, _, replies = market
    skill = publish(author)
    review = f"{ROOT}/skills/{skill}/review"
    declined = order(buyer, skill).json()["id"]
    assert act(author, declined, "decline").is_success
    cancelled = order(buyer, skill).json()["id"]
    assert act(buyer, cancelled, "cancel").is_success
    job = order(buyer, skill).json()["id"]
    assert _listing(buyer, skill)["accepted_count"] == 0
    replies.append(json.dumps(dict(type="question", body="Which key?")))
    key = str(uuid4())
    for _ in range(2):
        assert act(author, job, "approve", key=key, version=1).is_success
    until(buyer, job, "needs_input")
    assert buyer.put(review, json=dict(stars=3)).status_code == 403
    assert _listing(buyer, skill)["accepted_count"] == 1
    for action in ("reply", "revise", "revise"):
        replies.append(json.dumps(dict(type="delivery", body="Use a stable key.")))
        assert act(buyer, job, action, "Use the ID").is_success
        until(buyer, job, "delivered")
        assert _listing(buyer, skill)["accepted_count"] == 1
    assert act(buyer, job, "accept").json()["billing"]["turns"] == 3
    _assert_rating(_listing(buyer, skill), None, 0, 0, None)
    assert workspace(author)["skills"][0]["accepted_count"] == 1
    job = order(buyer, skill).json()["id"]
    replies.append(json.dumps(dict(type="question", body="Which key?")))
    assert act(author, job, "approve").is_success
    until(buyer, job, "needs_input")
    assert act(buyer, job, "cancel").is_success
    assert _listing(buyer, skill)["accepted_count"] == 2
    job = order(buyer, skill).json()["id"]
    assert act(author, job, "approve").is_success
    until(buyer, job, "failed")
    assert _listing(buyer, skill)["accepted_count"] == 3


def test_legacy_receipts_and_settled_holds_count_without_backfilling_reviews(market):
    author, buyer, _, _ = market
    hosted = author.app.state.hosted
    skill = publish(author)
    owner, viewer = [workspace(client)["account_id"] for client in (author, buyer)]
    # An old task with missing approval evidence must not inflate the count.
    with hosted.database.connect() as c:
        for job in ("legacy", "unconfirmed"):
            c.execute(
                """INSERT INTO hosted_tasks(id,service_id,buyer,seller,title,price,
                   created_at,updated_at,status,delivered_once)
                   VALUES(?,?,?,?,'Legacy',5,1,2,'completed',1)""",
                (job, skill, viewer, owner),
            )
        c.execute("INSERT INTO hosted_commands VALUES(?,'approved','stub','legacy')", (owner,))
        c.execute("INSERT INTO hosted_holds VALUES('legacy',?,?,5,'settled')", (viewer, owner))
    review = f"{ROOT}/skills/{skill}/review"
    before = buyer.get(review + "s").json()
    assert before["accepted_count"] == 1 and before["can_review"]
    _assert_rating(before, None, 0, 0, None)
    _assert_rating(buyer.put(review, json=dict(stars=4)).json(), 4, 1, 1, 100)


def test_visibility_rechecked_after_probe_before_review_write(market, monkeypatch):
    author, buyer, _, _ = market
    hosted = author.app.state.hosted
    skill = publish(author)
    _delivered(market, buyer, skill)
    path = f"{ROOT}/skills/{skill}"

    def restrict_during_probe(identifier, viewer):
        assert identifier == skill
        assert author.put(path, json={**OFFER, "audience": "friends"}).is_success
        return None

    with monkeypatch.context() as patch:
        patch.setattr(hosted, "probe", restrict_during_probe)
        assert buyer.put(path + "/review", json=dict(stars=4)).status_code == 404
    assert author.put(path, json={**OFFER, "audience": "everyone"}).is_success
    _assert_rating(_listing(buyer, skill), None, 0, 0, None)


def test_session_and_account_checked_before_disclosing_private_review_status(market, monkeypatch):
    author, buyer, _, _ = market
    skill = publish(author)
    path = f"{ROOT}/skills/{skill}/reviews"
    mismatch = {"X-Hivelane-Account": workspace(author)["account_id"]}
    assert buyer.get(path, headers=mismatch).status_code == 409
    assert buyer.put(path[:-1], headers=mismatch, json=dict(stars=5)).status_code == 409

    def logout_during_probe(identifier, viewer):
        assert identifier == skill
        assert buyer.delete("/api/auth/session").status_code == 204
        return None

    monkeypatch.setattr(author.app.state.hosted, "probe", logout_during_probe)
    assert buyer.get(path).status_code == 401


@pytest.mark.parametrize("closing", ["author", "client"])
def test_closure_removes_owned_skill_or_reviewer_feedback(market, closing):
    author, buyer, _, _ = market
    guest = TestClient(author.app)
    skill = publish(author)
    job = _delivered(market, buyer, skill)
    assert act(buyer, job, "accept").is_success
    assert buyer.put(f"{ROOT}/skills/{skill}/review", json=dict(stars=4)).is_success
    account = author if closing == "author" else buyer
    response = account.post(
        "/api/account/delete",
        json=dict(username=closing, current_password="synthetic-passphrase"),
    )
    assert response.status_code == 204
    with author.app.state.hosted.database.connect() as c:
        assert not c.execute("SELECT 1 FROM hosted_reviews").fetchone()
    public = guest.get(f"{ROOT}/directory/{skill}/reviews")
    if closing == "author":
        assert public.status_code == 404
    else:
        _assert_rating(public.json(), None, 0, 0, None)
