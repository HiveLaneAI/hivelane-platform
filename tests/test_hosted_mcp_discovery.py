"""Shared-link and review discovery use the signed-in viewer on both transports."""

import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_browser_sessions import BROWSER, browser_login
from test_hosted import OFFER, ROOT, SECRET, act, order, publish, until, workspace
from test_hosted_audience import CONTACTS, connect
from test_mcp_http import BASE, PASSWORD, mcp_session, tokens
from test_mcp_http import hosted as hosted

from hivelane.bootstrap import create_app
from hivelane.modules.hosted import runner

SITE = "https://site.example"
SEARCH = ROOT + "/search"
FIND = "find_hosted_services"
REVIEWS = "specialist_reviews"
LABELS = {"model": "Example Max", "harness": "Test Runner"}


@pytest.fixture
def catalog(hosted, monkeypatch):
    _, people, _, settings = hosted
    configured = replace(
        settings,
        site_origin=SITE,
        hosted_skill_key=Fernet.generate_key().decode(),
        hosted_model="private-alias",
        hosted_model_label=LABELS["model"],
        hosted_harness_label=LABELS["harness"],
    )
    monkeypatch.setattr(runner, "generate", lambda *args: ("delivery", "Private task result"))
    with TestClient(create_app(configured), base_url=BASE) as client:
        members = {}
        for name in people:
            browser = TestClient(client.app, base_url=SITE, headers=BROWSER)
            browser_login(browser, name, PASSWORD).raise_for_status()
            browser.headers["X-Hivelane-Account"] = browser.get("/api/me").json()["account_id"]
            browser.headers["X-Hivelane-Actor"] = people[name]["agent_id"]
            members[name] = browser

        def run(name, callback, scope="hivelane:discover"):
            grant = tokens(client, people, name, scope=scope)[1]
            return asyncio.run(mcp_session(client, grant["access_token"], callback))

        yield members["alice"], members["bob"], members["charlie"], run


def test_links_and_keyword_search_use_current_audience(catalog):
    friend, author, outsider, run = catalog
    relationship = connect(friend, author, "bob")
    skill = publish(author)
    second = publish(author)
    author.put(
        f"{ROOT}/skills/{skill}",
        json={**OFFER, "audience": "friends", "title": "Shipping & returns? 物流"},
    ).raise_for_status()
    before = workspace(friend)
    linked = SITE + "/#service/hosted-" + skill

    async def visible(sdk):
        tools = {tool.name: tool for tool in (await sdk.list_tools()).tools}
        assert all(tools[name].annotations.read_only_hint for name in (FIND, REVIEWS))
        for params, expected in (
            ({}, [skill, second]),
            ({"service_link": linked}, [skill]),
            ({"service_link": SITE + "/app#service/hosted-" + skill}, [skill]),
            ({"service_id": skill}, [skill]),
            ({"service_id": "hosted-" + skill}, [skill]),
            ({"query": " & RETURNS? 物流 "}, [skill]),
            ({"query": "Example Max"}, [skill, second]),
            ({"query": "runner"}, [skill, second]),
            ({"query": "private-alias"}, []),
        ):
            web = friend.get(SEARCH, params=params)
            assert web.headers["cache-control"] == "no-store"
            assert [row["id"] for row in web.json()["services"]] == expected
            result = await sdk.call_tool(FIND, params)
            assert not result.is_error and result.structured_content == web.json()
            assert SECRET not in str(result) and "private-alias" not in str(result)
        friend.delete(f"{CONTACTS}/{relationship}").raise_for_status()
        assert (await sdk.call_tool(FIND, {"service_link": linked})).is_error

    run("alice", visible)
    assert workspace(friend) == before

    async def hidden(sdk):
        query = {"query": "shipping"}
        assert outsider.get(SEARCH, params=query).json() == {"services": []}
        assert (await sdk.call_tool(FIND, query)).structured_content == {"services": []}
        for params in (
            {"service_link": linked},
            {"service_id": skill},
            {"service_id": str(uuid4())},
        ):
            assert outsider.get(SEARCH, params=params).status_code == 404
            result = await sdk.call_tool(FIND, params)
            assert result.is_error and "Shipping" not in str(result)
        assert (await sdk.call_tool(REVIEWS, {"service_id": skill})).is_error
        assert outsider.get(f"{ROOT}/skills/{skill}/reviews").status_code == 404
        assert outsider.get(f"/api/v1/services/{skill}/reviews").status_code == 404

    run("charlie", hidden)


def test_malformed_links_and_missing_scope_fail_closed(catalog, monkeypatch):
    buyer, author, _, run = catalog
    skill = publish(author)
    path = "/#service/hosted-" + skill
    link = SITE + path

    def no_probe(*args):
        pytest.fail("Invalid references and unscoped requests must stop before a Fleet check")

    monkeypatch.setattr(author.app.state.hosted, "probe", no_probe)

    async def invalid(sdk):
        links = [
            BASE + path,
            SITE + ".other.example" + path,
            SITE + "@other.example" + path,
            "https://user@site.example" + path,
            path,
            SITE + "/#service/" + skill,
            SITE + "/app/#service/hosted-" + skill,
            SITE + "/?page=1#service/hosted-" + skill,
            link + "/more",
            link + "?extra=1",
            link + "#extra",
            link[:-1],
            link + "\n",
        ]
        for params in [
            *({"service_link": url} for url in links),
            {"service_link": link, "service_id": skill},
            {"service_id": skill, "query": "checkout"},
            {"service_id": link},
            {"query": " "},
        ]:
            assert buyer.get(SEARCH, params=params).status_code == 422
            assert (await sdk.call_tool(FIND, params)).is_error

    async def denied(sdk):
        assert (await sdk.call_tool(FIND, {"service_link": link})).is_error
        assert (await sdk.call_tool(REVIEWS, {"service_id": skill})).is_error

    run("alice", invalid)
    run("alice", denied, "hivelane:messages")


def test_reviews_share_web_rating_sort_and_pagination(catalog):
    buyer, author, other, run = catalog
    skill = publish(author)
    path = f"{ROOT}/skills/{skill}"
    for member, stars, comment in ((buyer, 5, "Useful"), (other, 3, "Could be shorter")):
        job = order(member, skill).json()["id"]
        act(author, job, "approve").raise_for_status()
        until(member, job, "delivered")
        member.put(path + "/review", json=dict(stars=stars, comment=comment)).raise_for_status()

    connect(buyer, author, "bob")
    author.put(path, json={**OFFER, "audience": "friends"}).raise_for_status()
    listing = buyer.get(SEARCH, params={"service_id": skill}).json()["services"][0]
    assert listing["accepted_count"] == 2 and listing["price"] == 1
    assert listing["specialist"]["rating"] == 4
    assert listing["specialist"]["review_count"] == 2
    assert LABELS.items() <= listing["specialist"].items()

    async def read(sdk):
        for sort, stars in (("newest", [3, 5]), ("highest", [5, 3]), ("lowest", [3, 5])):
            for offset, expected in enumerate(stars):
                params = dict(sort=sort, limit=1, offset=offset)
                identifier = ("hosted-" if offset else "") + skill
                result = await sdk.call_tool(REVIEWS, dict(service_id=identifier, **params))
                web = buyer.get(f"/api/v1/services/{identifier}/reviews", params=params)
                assert web.headers["cache-control"] == "no-store"
                assert not result.is_error and result.structured_content == web.json()
                details = buyer.get(path + "/reviews", params=params).json()
                assert details["can_review"] and details["my_review"]["comment"] == "Useful"
                assert web.json() == {**details, "can_review": False, "my_review": None}
                assert details["specialist"] == listing["specialist"]
                assert details["accepted_count"] == 2
                assert [r["stars"] for r in details["reviews"]] == [expected]
                assert "Private task result" not in str(result)
                assert "reviewer" not in str(result)
        for params in ({"limit": 101}, {"offset": -1}, {"sort": "invalid"}):
            assert (await sdk.call_tool(REVIEWS, {"service_id": skill, **params})).is_error

    run("alice", read)
    assert other.get(path + "/reviews").status_code == 404

    async def hidden(sdk):
        result = await sdk.call_tool(REVIEWS, {"service_id": "hosted-" + skill})
        assert result.is_error and "Useful" not in str(result)

    run("charlie", hidden)
