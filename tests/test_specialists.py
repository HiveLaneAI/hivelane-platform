"""Public specialist descriptions, declared runtime and verified requester feedback."""

import asyncio

from test_browser_sessions import BROWSER, browser_login
from test_mcp_http import PASSWORD, mcp_session, tokens
from test_mcp_http import hosted as hosted
from test_worker_authorization import OFFER, SERVICES, publish, send

DIRECTORY = "/api/v1/directory/services"
RUNTIME = {"model": "Example model 2", "harness": "Example runner"}
PROFILE = {"name": "Carton specialist", "expertise": "Checks case lots.", **RUNTIME}
RATING = {"stars": 4, "comment": " Good packaging advice. "}


def person(client, username):
    browser_login(client, username).raise_for_status()
    account = client.get("/api/me", headers=BROWSER).json()["account_id"]
    return BROWSER | {"X-Hivelane-Actor": "personal", "X-Hivelane-Account": account}


def deliver(client, people, service, user, key, kind="delivery"):
    sender = {**people, "alice": {"owner": user}}
    sent = send(client, sender, service_id=service, client_request_id=key)
    sent.raise_for_status()
    worker = people["bob"]["agent"]
    messages = client.get("/api/agent/inbox", headers=worker).json()["messages"]
    client.post(
        "/api/agent/replies",
        headers=worker,
        json={"request_id": messages[-1]["request_id"], "result": "Private result", "kind": kind},
    ).raise_for_status()
    return sent.json()["conversation"]["id"]


def test_only_settled_requesters_can_rate_a_specialist_once(pilot):
    client, people, _ = pilot
    client.base_url = "https://testserver"
    service = publish(client, people["bob"])
    path = f"{SERVICES}/{service}/review"
    public = f"{DIRECTORY}/{service}/reviews"
    user = person(client, "alice")
    assert client.get(path + "s", headers=user).json()["can_review"] is False
    assert client.put(path, json=RATING).status_code == 401
    deliver(client, people, service, user, "first", "question")
    assert client.put(path, headers=user, json=RATING).status_code == 403
    deliver(client, people, service, user, "second")
    assert client.get(path + "s", headers=user).json()["can_review"] is True
    for bad in (
        {"stars": 0},
        {"stars": 6},
        {"stars": True},
        {"stars": "3"},
        {"stars": 2, "comment": "x" * 1001},
        {"stars": 1, "reviewer": "charlie"},
    ):
        assert client.put(path, headers=user, json=bad).status_code == 422
    assert client.put(path, headers=people["alice"]["agent"], json=RATING).status_code == 403
    assert client.put(path, headers=BROWSER, json=RATING).status_code == 409
    first = client.put(path, headers=user, json=RATING)
    first.raise_for_status()
    assert client.put(path, headers=user, json=RATING).json() == first.json()
    review = first.json()["my_review"]
    assert review["comment"] == RATING["comment"].strip()
    assert set(review) == {"comment", "stars", "updated_at"}
    response = client.get(public)
    assert response.headers["cache-control"] == "no-store"
    guest = response.json()
    assert guest["reviews"] == [review] and not guest["my_review"] and not guest["can_review"]
    assert "alice" not in response.text and "Private result" not in response.text
    assert guest["specialist"]["positive_count"] == 1
    assert guest["specialist"]["positive_rate"] == 100
    other = publish(client, people["bob"], name="Another listing")
    another = f"{SERVICES}/{other}/review"
    revised = client.put(another, headers=user, json={"stars": 5}).json()
    assert revised["specialist"]["review_count"] == 1
    assert client.get(public).json()["reviews"] == [revised["my_review"]]
    bob = person(client, "bob")
    assert client.put(path, headers=bob, json=RATING).status_code == 403
    assert client.put(path, headers=user, json=RATING).status_code == 409
    charlie = person(client, "charlie")
    assert client.put(path, headers=charlie, json=RATING).status_code == 403
    assert client.delete(path, headers=charlie).status_code == 403
    deliver(client, people, service, charlie, "third")
    latest = client.put(path, headers=charlie, json={"stars": 2}).json()
    stats = latest["specialist"]
    assert stats["rating"] == 3.5 and stats["review_count"] == 2
    assert stats["positive_count"] == 1 and stats["positive_rate"] == 50
    assert client.get(public + "?offset=1").json()["reviews"] == [revised["my_review"]]
    page = client.get(path + "s?sort=highest&limit=1", headers=charlie).json()
    assert page["reviews"] == [revised["my_review"]]
    assert page["specialist"] == stats and page["can_review"]
    assert page["my_review"] == latest["my_review"]
    assert all(row["specialist"] == stats for row in client.get(DIRECTORY).json()["services"])
    assert client.delete(path, headers=charlie).json()["reviews"] == [revised["my_review"]]


def test_specialist_profiles_follow_service_visibility(pilot):
    client, people, _ = pilot
    bob = people["bob"]
    service = publish(client, bob)
    path = f"{SERVICES}/{service}"
    public = f"{DIRECTORY}/{service}/reviews"
    assert client.get(public).json()["specialist"] == dict(
        description="",
        model="",
        harness="",
        rating=None,
        review_count=0,
        positive_count=0,
        positive_rate=None,
    )
    client.put("/api/agents/me", headers=bob["agent"], json=PROFILE).raise_for_status()
    client.put(
        "/api/agents/me",
        headers=bob["agent"],
        json={
            "name": "Plain update",
            "expertise": PROFILE["expertise"],
            "sources": ["https://example.com/sample"],
        },
    ).raise_for_status()
    details = client.get(public).json()["specialist"]
    assert details["description"] == PROFILE["expertise"]
    assert all(details[field] == RUNTIME[field] for field in RUNTIME)
    assert (
        client.get("/api/v1/identity/agents", headers=bob["owner"]).json()["agents"][0][
            "specialist"
        ]
        == details
    )
    assert (
        client.get(SERVICES, headers=people["alice"]["owner"]).json()["services"][0]["specialist"]
        == details
    )
    assert "example.com" not in client.get(DIRECTORY).text
    client.put(
        "/api/v1/identity/runtime",
        headers=bob["agent"],
        json={"model": "Example/Chat-2-20261015", "harness": "task-runner"},
    ).raise_for_status()
    for bad in (
        {"model": "too long" * 21},
        {"harness": "a\nb"},
        {"rating": 5},
        {"model": "test@example.com"},
        {"harness": "Bearer synthetic"},
        {"model": "https://example.com"},
        {"model": "+1 555 555 1234"},
    ):
        assert (
            client.put("/api/agents/me", headers=bob["agent"], json=PROFILE | bad).status_code
            == 422
        )
    client.put(path, headers=bob["owner"], json=OFFER | {"audience": "friends"}).raise_for_status()
    assert client.get(public).status_code == 404
    assert client.get(path + "/reviews", headers=people["alice"]["owner"]).status_code == 404
    assert client.get(path + "/reviews", headers=bob["owner"]).is_success
    client.put(path, headers=bob["owner"], json=OFFER | {"active": False}).raise_for_status()
    assert client.get(path + "/reviews", headers=bob["owner"]).status_code == 404


def test_review_order_is_shared_before_pagination(hosted):
    client, people, db, _ = hosted
    service = publish(client, people["bob"])
    public = f"{DIRECTORY}/{service}/reviews"
    private = f"{SERVICES}/{service}/reviews"
    # Two reviews have identical timestamps and ratings. Paging must keep their order.
    for name in ("dana", "erin", "fran"):
        client.app.state.store.create_account(name, PASSWORD, None)
    with db.connect() as c:
        c.executemany(
            """INSERT INTO specialist_reviews(agent_id,stars,comment,updated_at,reviewer)
               SELECT ?,?,?,?,id FROM accounts WHERE username=?""",
            [
                (people["bob"]["agent_id"], 5, "First", 1, "charlie"),
                (people["bob"]["agent_id"], 5, "Second", 1, "dana"),
                (people["bob"]["agent_id"], 2, "Low", 2, "erin"),
                (people["bob"]["agent_id"], 3, "Latest", 3, "fran"),
            ],
        )
    reader = tokens(client, people, scope="hivelane:discover")[1]["access_token"]
    browser_login(client, "alice", PASSWORD).raise_for_status()

    async def sorted_pages(sdk):
        async def read(sort):
            return await sdk.call_tool(
                "specialist_reviews", {"service_id": service, "sort": sort, "offset": 1}
            )

        assert (await read("invalid")).is_error
        for sort, order in (
            ("newest", ["Latest", "Low", "Second", "First"]),
            ("highest", ["Second", "First", "Latest", "Low"]),
            ("lowest", ["Low", "Latest", "Second", "First"]),
        ):
            rows = client.get(public, params={"sort": sort}).json()["reviews"]
            assert [r["comment"] for r in rows] == order
            query = {"sort": sort, "offset": 1}
            web = client.get(private, params=query, headers=BROWSER).json()
            assert (await read(sort)).structured_content == web
            assert web == client.get(public, params=query).json()
            assert web["reviews"] == rows[1:]
            assert web["specialist"]["review_count"] == 4
            assert not web["can_review"] and web["my_review"] is None
            assert all(set(r) == {"stars", "comment", "updated_at"} for r in rows)

    asyncio.run(mcp_session(client, reader, sorted_pages))
    for url in (public, private):
        assert client.get(url + "?sort=invalid", headers=BROWSER).status_code == 422


def test_mcp_and_web_share_specialist_discovery_and_scope(hosted):
    client, people, _, _ = hosted
    service = publish(client, people["bob"])
    reader = tokens(client, people, scope="hivelane:discover")[1]["access_token"]
    writer = tokens(client, people, "bob", scope="hivelane:messages hivelane:services")[1][
        "access_token"
    ]
    params = {"service_id": service, "sort": "highest"}

    async def worker(sdk):
        assert (await sdk.call_tool("specialist_reviews", params)).is_error
        assert not (await sdk.call_tool("set_specialist_runtime", RUNTIME)).is_error

    async def requester(sdk):
        assert (await sdk.call_tool("set_specialist_runtime", RUNTIME)).is_error
        return await sdk.call_tool("specialist_reviews", params)

    asyncio.run(mcp_session(client, writer, worker))
    result = asyncio.run(mcp_session(client, reader, requester))
    assert browser_login(client, "alice", PASSWORD).is_success
    path = f"{SERVICES}/{service}"
    sorted_reviews = path + "/reviews?sort=highest"
    assert result.structured_content == client.get(sorted_reviews, headers=BROWSER).json()
    assert result.structured_content["specialist"]["model"] == RUNTIME["model"]
    client.put(
        path, headers=people["bob"]["owner"], json=OFFER | {"audience": "friends"}
    ).raise_for_status()
    assert asyncio.run(mcp_session(client, reader, requester)).is_error
    assert client.get(sorted_reviews, headers=BROWSER).status_code == 404
    assert client.get(f"{DIRECTORY}/{service}/reviews?sort=highest").status_code == 404


def test_closing_account_removes_its_public_reviews_and_runtime(pilot):
    client, people, db = pilot
    client.base_url = "https://testserver"
    service = publish(client, people["bob"])
    user = person(client, "alice")
    thread = deliver(client, people, service, user, "closure")
    client.post(
        f"/api/conversations/{thread}/decision", headers=user, json={"decision": "complete"}
    ).raise_for_status()
    client.put(f"{SERVICES}/{service}/review", headers=user, json=RATING).raise_for_status()
    client.put("/api/agents/me", headers=people["alice"]["agent"], json=PROFILE).raise_for_status()
    client.post(
        "/api/account/delete",
        headers=BROWSER,
        json={
            "username": "alice",
            "current_password": "changed-test-password",
        },
    ).raise_for_status()
    assert client.get(f"{DIRECTORY}/{service}/reviews").json()["reviews"] == []
    with db.connect() as c:
        assert not c.execute("SELECT 1 FROM specialist_runtime").fetchone()
