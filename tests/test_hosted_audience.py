"""One audience policy for discovery, copied links, quotes and approval."""

import json
from dataclasses import replace
from uuid import uuid4

from fastapi.testclient import TestClient
from test_hosted import DOC, OFFER, ROOT, SECRET, act, order, publish, signup, until, workspace
from test_hosted import market as market
from test_hosted_availability import peer as peer

from hivelane.main import create_app

CONTACTS = "/api/account/contacts"
PRIVACY = "/api/account/privacy"


def connect(sender, recipient, name):
    sender.post(CONTACTS, json={"target": name}).raise_for_status()
    request = recipient.get(CONTACTS).json()["received"][0]["id"]
    recipient.post(f"{CONTACTS}/{request}/accept").raise_for_status()
    return request


def services(client, public=False):
    response = client.get(ROOT + ("/directory" if public else "/search"))
    response.raise_for_status()
    assert "no-store" in response.headers["cache-control"]
    assert SECRET not in response.text and "worker_id" not in response.text
    return {s["id"]: s for s in response.json()["services"]}


def test_explicit_first_publication_and_legacy_edits(market):
    author, buyer, _, _ = market
    upload = author.post(ROOT + "/skills", files={"file": ("SKILL.md", DOC)}).json()
    skill = upload["id"]
    path = f"{ROOT}/skills/{skill}"
    assert upload["audience"] is None
    previous = {k: v for k, v in OFFER.items() if k != "audience"}
    assert author.put(path, json=previous).status_code == 409
    assert author.put(path, json={**OFFER, "audience": "public"}).status_code == 422
    assert not services(author)
    author.put(path, json={**OFFER, "audience": "friends"}).raise_for_status()
    assert skill not in services(buyer)
    for status in ("paused", "published"):
        saved = author.put(path, json={**previous, "status": status})
        assert saved.json()["audience"] == "friends"
        assert not services(buyer) and not services(author, public=True)
    assert services(author)[skill]["audience"] == "friends"
    assert order(author, skill, quote=services(author)[skill]["quote"]).status_code == 409
    assert (
        buyer.get(
            ROOT + "/search", headers={"X-Hivelane-Account": author.headers["X-Hivelane-Account"]}
        ).status_code
        == 409
    )


def test_service_links_and_quotes_follow_confirmed_relationships(market):
    author, friend, requests, _ = market
    second, other = signup(author.app, "second"), signup(author.app, "outside")
    guest = TestClient(author.app)
    path = ROOT + "/skills/"
    for member in (friend, author):
        member.put(PRIVACY, json={"network_visible": True}).raise_for_status()
    skill = publish(author)
    direct = path + skill
    public = f"{ROOT}/directory/{skill}/reviews"
    outside = services(other)[skill]
    assert all(skill in services(user) for user in (author, friend, second, other))
    assert services(guest, True)[skill] == outside
    assert guest.get(public).is_success
    author.put(direct, json={**OFFER, "audience": "friends"}).raise_for_status()
    assert not services(guest, True) and guest.get(public).status_code == 404
    assert order(other, skill, quote=outside["quote"]).status_code == 409
    friend.post(CONTACTS, json={"target": "author"}).raise_for_status()
    req = author.get(CONTACTS).json()["received"][0]["id"]
    assert not services(friend)
    author.post(f"{CONTACTS}/{req}/accept").raise_for_status()
    connect(second, friend, "client")
    for audience, viewers in (
        ("friends", (author, friend)),
        ("extended", (author, friend, second)),
    ):
        author.put(direct, json={**OFFER, "audience": audience}).raise_for_status()
        quote = services(author)[skill]["quote"]
        for user in (author, friend, second, other):
            allowed = user in viewers
            assert (skill in services(user)) == allowed
            assert not services(user, True)
            assert user.get(direct + "/reviews").status_code == (200 if allowed else 404)
            if not allowed:
                before = workspace(user)
                denied = order(user, skill, quote=quote)
                assert denied.status_code == 409 and OFFER["title"] not in denied.text
                assert workspace(user) == before
    friend.put(PRIVACY, json={"friends_audience": "private"}).raise_for_status()
    assert not services(second) and skill in services(friend)
    friend.put(PRIVACY, json={"friends_audience": "friends"}).raise_for_status()
    assert skill in services(second)
    for member in (friend, author):
        member.put(PRIVACY, json={"network_visible": False}).raise_for_status()
        assert not services(second)
        assert order(second, skill, quote=quote).status_code == 409
        member.put(PRIVACY, json={"network_visible": True}).raise_for_status()
    friend.delete(f"{CONTACTS}/{req}").raise_for_status()
    assert not services(friend) and not services(second)
    assert order(friend, skill, quote=quote).status_code == 409
    assert not requests


def test_lost_access_before_approval_releases_once_but_keeps_accepted_orders(market):
    author, buyer, requests, replies = market
    skill = publish(author)
    first, pending = [order(buyer, skill).json()["id"] for _ in range(2)]
    replies.append(json.dumps(dict(type="delivery", body="First draft")))
    act(author, first, "approve").raise_for_status()
    until(buyer, first, "delivered")
    author.put(f"{ROOT}/skills/{skill}", json={**OFFER, "audience": "friends"}).raise_for_status()
    key = str(uuid4())
    for _ in range(2):
        assert act(author, pending, "approve", key=key, version=1).json()["status"] == "declined"
    assert workspace(buyer)["wallet"]["held"] == 0 and len(requests) == 1
    replies.append(json.dumps(dict(type="delivery", body="Revised draft")))
    act(buyer, first, "revise", "Please shorten").raise_for_status()
    until(buyer, first, "delivered")
    act(buyer, first, "accept").raise_for_status()
    detail = buyer.get(f"{ROOT}/tasks/{first}").json()
    assert not detail["can_review"] and not detail["has_review"]
    assert workspace(buyer)["wallet"]["available"] == 98
    assert workspace(author)["skills"][0]["accepted_count"] == 1


def test_scope_narrows_during_readiness_and_labels_are_operator_selected(peer):
    config = replace(
        peer.settings, hosted_model_label="Test model", hosted_harness_label="Test engine"
    )
    with TestClient(create_app(config)) as guest:
        author, buyer = signup(guest.app, "author"), signup(guest.app, "buyer")
        skill = publish(author)
        peer.ready.add(skill)
        listing = services(guest, True)[skill]
        for profile in (listing["specialist"], workspace(author)["skills"][0]["specialist"]):
            assert profile["model"] == "Test model" and profile["harness"] == "Test engine"
        assert config.hosted_fleet_url not in str(listing)
        path = f"{ROOT}/skills/{skill}"

        def restrict():
            peer.on_check = None
            author.put(path, json={**OFFER, "audience": "friends"}).raise_for_status()

        for operation in ("directory", "reviews", "request"):
            author.put(path, json=OFFER).raise_for_status()
            quote = services(buyer)[skill]["quote"]
            peer.on_check = restrict
            if operation == "directory":
                assert not services(buyer)
            elif operation == "reviews":
                assert buyer.get(path + "/reviews").status_code == 404
            else:
                assert order(buyer, skill, quote=quote).status_code == 409
            assert peer.on_check is None
            checks = len(peer.checks)
            assert not services(buyer) and not services(guest, True)
            assert buyer.get(path + "/reviews").status_code == 404
            assert order(buyer, skill, quote=quote).status_code == 409
            assert len(peer.checks) == checks
        assert workspace(buyer)["tasks"] == [] and workspace(buyer)["wallet"]["held"] == 0


def test_revoked_session_and_nonpublic_runtime_never_leak(peer):
    with TestClient(create_app(peer.settings)) as guest:
        author, buyer = signup(guest.app, "author"), signup(guest.app, "buyer")
        skill = publish(author)
        peer.ready.add(skill)
        visible = services(buyer)[skill]
        assert not visible["specialist"]["model"] and not visible["specialist"]["harness"]

        def revoke():
            peer.on_check = None
            buyer.delete("/api/auth/session").raise_for_status()

        peer.on_check = revoke
        assert buyer.get(ROOT + "/search").status_code == 401
