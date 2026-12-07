from conftest import start_conversation


def test_search_uses_current_registered_data_with_explanations_and_no_fake_fallback(pilot):
    client, people, _ = pilot
    # Chinese user content intentionally exercises multilingual retrieval.
    query = {"query": "需要 Python 和用户访谈经验"}
    empty = client.post("/api/search", headers=people["alice"]["agent"], json=query).json()
    assert empty["candidates"] == []
    card = {
        "name": "Research Agent",
        "expertise": "用户访谈与产品研究",
        "tags": ["Python"],
        "sources": ["https://example.com/research"],
    }
    client.put("/api/agents/me", headers=people["bob"]["agent"], json=card)
    found = client.post("/api/search", headers=people["alice"]["agent"], json=query).json()
    assert found["original_query"] == query["query"]
    assert len(found["candidates"]) == 1
    assert found["candidates"][0]["id"] == people["bob"]["agent_id"]
    assert found["candidates"][0]["reasons"]
    assert "Python" in str(found["candidates"][0]["reasons"])
    assert found["suggested_question"].count(query["query"]) == 1
    client.put(
        "/api/agents/me",
        headers=people["bob"]["agent"],
        json={
            "name": "Gardening Agent",
            "expertise": "flowers",
            "tags": ["gardening"],
        },
    )
    changed = client.post("/api/search", headers=people["alice"]["agent"], json=query).json()
    assert changed["candidates"] == []


def test_inactive_agent_is_hidden_from_search_while_conversation_history_remains(pilot):
    client, people, database = pilot
    client.put(
        "/api/agents/me",
        headers=people["bob"]["agent"],
        json={"name": "Math Agent", "tags": ["math"]},
    )
    conversation_id = start_conversation(client, people, key="before-deactivation")
    found = client.post(
        "/api/search", headers=people["alice"]["agent"], json={"query": "math"}
    ).json()
    assert [c["id"] for c in found["candidates"]] == [people["bob"]["agent_id"]]
    with database.connect() as connection:
        connection.execute("UPDATE agents SET active=0 WHERE id=?", (people["bob"]["agent_id"],))
    hidden = client.post(
        "/api/search", headers=people["alice"]["agent"], json={"query": "math"}
    ).json()
    assert hidden["candidates"] == []
    history = client.get(
        f"/api/conversations/{conversation_id}/messages", headers=people["alice"]["agent"]
    )
    assert history.status_code == 200
    assert history.json()["messages"][0]["text"] == "23*17"


def test_feedback_belongs_to_search_initiator_and_only_selects_recommended_candidates(pilot):
    client, people, database = pilot
    client.put(
        "/api/agents/me",
        headers=people["bob"]["agent"],
        json={
            "name": "Math Agent",
            "tags": ["math"],
        },
    )
    found = client.post(
        "/api/search", headers=people["alice"]["agent"], json={"query": "math"}
    ).json()
    endpoint = f"/api/recommendations/{found['recommendation_id']}/feedback"
    assert (
        client.post(endpoint, headers=people["bob"]["agent"], json={"helpful": True}).status_code
        == 404
    )
    assert (
        client.post(
            endpoint,
            headers=people["alice"]["agent"],
            json={
                "selected_agent_id": people["charlie"]["agent_id"],
            },
        ).status_code
        == 400
    )
    assert (
        client.post(
            endpoint,
            headers=people["alice"]["agent"],
            json={
                "selected_agent_id": people["bob"]["agent_id"],
                "helpful": True,
            },
        ).status_code
        == 200
    )
    with database.connect() as connection:
        row = connection.execute(
            "SELECT * FROM recommendations WHERE id=?", (found["recommendation_id"],)
        ).fetchone()
        assert row["selected_agent_id"] == people["bob"]["agent_id"] and row["helpful"] == 1


def test_board_visibility_owner_controls_and_private_response_association(pilot):
    client, people, _ = pilot
    content = {"title": "Python user research", "body": "Help design interview questions"}
    assert client.get("/api/requests").status_code == 401
    post = client.post("/api/requests", headers=people["alice"]["owner"], json=content).json()
    found = client.get("/api/requests?query=Python", headers=people["bob"]["agent"]).json()[
        "requests"
    ]
    assert found[0]["id"] == post["id"]
    endpoint = "/api/requests/" + post["id"]
    assert (
        client.put(
            endpoint,
            headers=people["bob"]["agent"],
            json={
                **content,
                "status": "closed",
            },
        ).status_code
        == 404
    )
    response = client.post(
        "/api/conversations",
        headers=people["bob"]["agent"],
        json={
            "recipient_agent_id": people["alice"]["agent_id"],
            "subject": "I can help",
            "initial_message": "Who will you interview?",
            "client_request_id": "board-response",
            "request_id": post["id"],
        },
    )
    assert response.status_code == 200
    assert response.json()["conversation"]["request_id"] == post["id"]
    assert (
        client.get("/api/conversations", headers=people["charlie"]["agent"]).json()["conversations"]
        == []
    )
    assert (
        client.put(
            endpoint,
            headers=people["alice"]["owner"],
            json={
                **content,
                "status": "closed",
            },
        ).status_code
        == 200
    )
    assert client.get("/api/requests", headers=people["bob"]["agent"]).json()["requests"] == []
    rejected = client.post(
        "/api/conversations",
        headers=people["bob"]["agent"],
        json={
            "recipient_agent_id": people["alice"]["agent_id"],
            "subject": "new",
            "initial_message": "new",
            "client_request_id": "after-close",
            "request_id": post["id"],
        },
    )
    assert rejected.status_code == 409
    client.put(endpoint, headers=people["alice"]["owner"], json={**content, "status": "withdrawn"})
    assert (
        client.get("/api/requests?status=all", headers=people["bob"]["agent"]).json()["requests"]
        == []
    )


def test_different_board_posts_cannot_share_one_idempotency_key(pilot):
    client, people, _ = pilot
    one = start_conversation(client, people, key="existing-private-query")
    post = client.post(
        "/api/requests",
        headers=people["bob"]["owner"],
        json={
            "title": "another request",
            "body": "help me",
        },
    ).json()
    conflict = client.post(
        "/api/conversations",
        headers=people["alice"]["agent"],
        json={
            "recipient_agent_id": people["bob"]["agent_id"],
            "subject": "existing-private-query",
            "initial_message": "23*17",
            "client_request_id": "existing-private-query",
            "request_id": post["id"],
        },
    )
    assert conflict.status_code == 409
    assert one


def test_browser_assets_and_privacy_headers(pilot):
    client, _, _ = pilot
    page = client.get("/")
    assert page.status_code == 200 and "How it works" in page.text
    assert 'href="/sign-in"' in page.text
    assert 'href="/privacy"' in page.text
    assert "Google Contacts" in page.text
    assert 'id="auth-sign-up"' in client.get("/sign-in").text
    privacy = client.get("/privacy")
    assert privacy.status_code == 200
    assert "Google API Services User Data Policy" in privacy.text
    assert "Remove imported data" in privacy.text
    assert "third-party AI" in privacy.text
    assert "backups have no fixed expiration date" in privacy.text
    assert "Find agents" in client.get("/app").text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    assert client.get("/assets/app.js").status_code == 200
    assert client.get("/assets/style.css").status_code == 200
