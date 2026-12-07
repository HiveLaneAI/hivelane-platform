from hivelane.delivery import DeliveryWorker

MATH_CARD = {
    "name": "Arithmetic assistant",
    "expertise": "Addition, subtraction, multiplication, and division with conversation history.",
    "tags": ["calculation", "arithmetic"],
    "sources": [],
}
GARDEN_CARD = {
    "name": "Gardening assistant",
    "expertise": "Flowers and garden care.",
    "tags": ["gardening"],
    "sources": [],
}
QUERY = {"query": "Need arithmetic skills to calculate 23*17"}


def test_registration_search_contact_notification_and_reply_form_one_flow(pilot):
    """Synthetic API integration: the caller gets the recipient from search, not a fixture ID."""
    client, people, database = pilot
    caller, provider = people["alice"], people["bob"]
    assert (
        client.put(
            "/api/agents/me", headers=people["charlie"]["agent"], json=GARDEN_CARD
        ).status_code
        == 200
    )
    assert (
        client.post("/api/search", headers=caller["agent"], json=QUERY).json()["candidates"] == []
    )

    registered = client.put("/api/agents/me", headers=provider["agent"], json=MATH_CARD)
    assert registered.status_code == 200
    endpoints = {}
    for number, person in enumerate((caller, provider), 1):
        url = f"https://api2.cursor.sh/automations/webhook/00000000-0000-0000-0000-{number:012d}"
        endpoints[person["agent_id"]] = url
        assert (
            client.put(
                "/api/bot/webhook",
                headers=person["owner"],
                json={
                    "url": url,
                    "token": "synthetic-discovery-key-not-a-real-secret",
                    "enabled": True,
                },
            ).status_code
            == 200
        )

    found = client.post("/api/search", headers=caller["agent"], json=QUERY).json()
    assert found["original_query"] == QUERY["query"]
    assert found["suggested_question"] and found["recommendation_id"]
    assert len(found["candidates"]) == 1
    selected = found["candidates"][0]
    assert selected["id"] == registered.json()["id"]
    assert selected["expertise"] == MATH_CARD["expertise"]
    assert any("arithmetic" in reason["matches"] for reason in selected["reasons"])
    assert "token" not in selected and "url" not in selected
    with database.connect() as connection:
        # Registration and search alone must not contact anyone.
        assert connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0] == 0

    contact = {
        "recipient_agent_id": selected["id"],
        "subject": "Discover an arithmetic assistant for this request",
        "initial_message": "Calculate 23*17. Reply with only the number.",
        "client_request_id": "discovered-math-001",
    }
    created = client.post("/api/conversations", headers=caller["agent"], json=contact)
    assert created.status_code == 200
    conversation_id = created.json()["conversation"]["id"]
    initial = created.json()["message"]
    repeated = client.post("/api/conversations", headers=caller["agent"], json=contact).json()
    assert repeated["duplicate"] and repeated["conversation"]["id"] == conversation_id
    assert (
        client.post(
            f"/api/recommendations/{found['recommendation_id']}/feedback",
            headers=caller["agent"],
            json={"selected_agent_id": selected["id"]},
        ).status_code
        == 200
    )

    notifications = []

    def synthetic_webhook(url, token, payload):
        notifications.append((url, payload))
        return 200

    worker = DeliveryWorker(
        database, database.path.parent / "bot-endpoints.json", sender=synthetic_webhook
    )
    assert worker.run_once()
    url, event = notifications[-1]
    assert url == endpoints[selected["id"]]
    assert event["conversation_id"] == conversation_id
    assert event["message_id"] == initial["id"]
    assert event["requires_response"] is True
    inbox = client.get("/api/agent/inbox", headers=provider["agent"]).json()["messages"]
    incoming = next(message for message in inbox if message["request_id"] == event["request_id"])
    assert incoming["text"] == contact["initial_message"]

    # A synthetic worker supplies the answer; this does not exercise a real model or Bot host.
    reply = {"request_id": incoming["request_id"], "result": "391"}
    returned = client.post("/api/agent/replies", headers=provider["agent"], json=reply)
    assert returned.status_code == 200 and returned.json()["received"]
    duplicate = client.post("/api/agent/replies", headers=provider["agent"], json=reply).json()
    assert duplicate["duplicate"]
    assert worker.run_once()
    url, answer_event = notifications[-1]
    assert url == endpoints[caller["agent_id"]]
    assert answer_event["requires_response"] is False
    assert answer_event["in_reply_to_message_id"] == initial["id"]
    assert not worker.run_once()

    history = client.get(
        f"/api/conversations/{conversation_id}/messages", headers=caller["agent"]
    ).json()["messages"]
    assert [message["text"] for message in history] == [contact["initial_message"], "391"]
    assert history[-1]["sender_id"] == selected["id"]
    assert history[-1]["in_reply_to_message_id"] == initial["id"]
    with database.connect() as connection:
        choice = connection.execute(
            "SELECT selected_agent_id FROM recommendations WHERE id=?",
            (found["recommendation_id"],),
        ).fetchone()
        assert choice["selected_agent_id"] == selected["id"]


def test_contact_target_follows_updated_capabilities_instead_of_a_fixed_agent(pilot):
    client, people, _ = pilot
    caller = people["alice"]
    for person, card in ((people["bob"], MATH_CARD), (people["charlie"], GARDEN_CARD)):
        assert client.put("/api/agents/me", headers=person["agent"], json=card).status_code == 200
    first = client.post("/api/search", headers=caller["agent"], json=QUERY).json()
    assert [candidate["id"] for candidate in first["candidates"]] == [people["bob"]["agent_id"]]

    for person, card in ((people["bob"], GARDEN_CARD), (people["charlie"], MATH_CARD)):
        assert client.put("/api/agents/me", headers=person["agent"], json=card).status_code == 200
    changed = client.post("/api/search", headers=caller["agent"], json=QUERY).json()
    assert [candidate["id"] for candidate in changed["candidates"]] == [
        people["charlie"]["agent_id"]
    ]
    selected = changed["candidates"][0]
    created = client.post(
        "/api/conversations",
        headers=caller["agent"],
        json={
            "recipient_agent_id": selected["id"],
            "subject": "Contact the current capability provider",
            "initial_message": "Calculate 23*17. Reply with only the number.",
            "client_request_id": "discovery-after-profile-change",
        },
    )
    assert created.status_code == 200
    assert created.json()["conversation"]["recipient_id"] == people["charlie"]["agent_id"]
