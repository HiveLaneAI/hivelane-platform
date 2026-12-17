"""The owner works as a person, and manages each Agent independently."""

from test_browser_sessions import BROWSER, browser_login
from test_worker_authorization import OFFER, SERVICES, publish, send, setup

PERSONAL = {**BROWSER, "X-Hivelane-Actor": "personal"}
AGENTS = "/api/v1/identity/agents"
THREADS = "/api/conversations"


def login(client, person, username="alice"):
    client.base_url = "https://testserver"
    browser_login(client, username).raise_for_status()
    return {**BROWSER, "X-Hivelane-Actor": person["agent_id"]}


def test_personal_scope_never_switches_or_impersonates_an_agent(pilot):
    client, p, _ = pilot
    owner = login(client, p["alice"])
    original = client.get("/api/me", headers=owner).json()["agent_id"]
    me = client.get("/api/me", headers=PERSONAL)
    me.raise_for_status()
    personal = me.json()["agent_id"]
    assert personal and personal != original
    assert client.get("/api/me", headers=BROWSER).json()["agent_id"] == original
    assert client.get("/api/me", headers=PERSONAL).json()["agent_id"] == personal
    agents = client.get(AGENTS, headers=BROWSER).json()["agents"]
    assert {a["id"] for a in agents} == {original}
    assert agents[0]["credentials_active"] and not agents[0]["worker_verified"]
    assert client.post("/api/auth/agent-token", headers=PERSONAL).status_code == 403
    for identifier in (personal, p["bob"]["agent_id"]):
        headers = {**BROWSER, "X-Hivelane-Actor": identifier}
        assert client.get("/api/me", headers=headers).status_code == 404
    for actor in ("personal", original):
        headers = {**p["alice"]["agent"], "X-Hivelane-Actor": actor}
        assert client.get(THREADS, headers=headers).status_code == 403
    assert client.get(THREADS + "?owned=true", headers=p["alice"]["agent"]).status_code == 403


def test_personal_web_requests_have_distinct_history_and_no_external_reply_route(pilot):
    client, p, db = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"])
    owner = login(client, p["alice"])
    personal = client.get("/api/me", headers=PERSONAL).json()["agent_id"]
    send(client, p, client_request_id="older").raise_for_status()
    result = send(client, {**p, "alice": {"owner": PERSONAL}}, service_id=service)
    result.raise_for_status()
    thread = result.json()["conversation"]["id"]
    assert worker.run_once() and len(calls) == 1
    client.post(
        f"{THREADS}/{thread}/messages",
        headers=p["bob"]["agent"],
        json={"text": "Clarify?", "client_message_id": "ask"},
    ).raise_for_status()
    with db.connect() as c:
        assert (
            c.execute(
                "SELECT recipient_id FROM deliveries WHERE status='inbox_only' "
                "ORDER BY message_id DESC"
            ).fetchone()[0]
            == personal
        )
    assert client.get(f"{THREADS}/{thread}/messages", headers=owner).status_code == 404
    assert client.get(f"{THREADS}/{thread}/messages", headers=PERSONAL).status_code == 200
    rows = client.get(THREADS + "?owned=true", headers=PERSONAL).json()["conversations"]
    assert [r["acting_agent_id"] for r in rows] == [personal, p["alice"]["agent_id"]]
    assert rows[0]["job_status"] == "replied"
    assert (
        client.get(THREADS + "?owned=true&limit=1&offset=1", headers=PERSONAL).json()[
            "conversations"
        ]
        == rows[1:]
    )


def test_manual_job_holds_first_dispatch_until_owner_approval(pilot):
    client, p, _ = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"], acceptance="manual", concurrent=1, daily=2)
    creation = send(client, p, service_id=service).json()["conversation"]
    thread = creation["id"]
    assert creation["job_status"] == "pending"
    assert send(client, p, service_id=service).json()["conversation"] == creation
    assert not worker.run_once()
    assert send(client, p, service_id=service, client_request_id="more").status_code == 409
    assert not client.get("/api/agent/inbox", headers=p["bob"]["agent"]).json()["messages"]
    path = f"{THREADS}/{thread}"
    assert client.get(path + "/messages", headers=p["bob"]["agent"]).status_code == 404
    assert (
        client.post(
            path + "/decision", headers=p["bob"]["agent"], json={"decision": "approve"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            path + "/messages",
            headers=p["alice"]["agent"],
            json={"text": "More", "client_message_id": "second"},
        ).status_code
        == 409
    )
    owner = login(client, p["bob"], "bob")
    assert client.get(path + "/messages", headers=owner).status_code == 200
    client.post(path + "/decision", headers=owner, json={"decision": "approve"}).raise_for_status()
    assert worker.run_once() and len(calls) == 1
    client.post(
        path + "/messages",
        headers=p["bob"]["agent"],
        json={"text": "More?", "client_message_id": "ask"},
    ).raise_for_status()
    assert send(client, p, service_id=service, client_request_id="more").status_code == 409
    user = login(client, p["alice"])
    client.post(path + "/decision", headers=user, json={"decision": "complete"}).raise_for_status()
    assert (
        client.post(
            path + "/messages",
            headers=p["alice"]["agent"],
            json={"text": "Again", "client_message_id": "again"},
        ).status_code
        == 409
    )
    send(client, p, service_id=service, client_request_id="more").raise_for_status()


def test_private_service_and_pause_are_enforced_outside_ui(pilot):
    client, p, _ = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"], audience="friends")
    assert not client.get("/api/v1/directory/services").json()["services"]
    assert send(client, p, service_id=service).status_code == 404
    client.put(f"{SERVICES}/{service}", headers=p["bob"]["owner"], json=OFFER).raise_for_status()
    assert send(client, p, service_id=service).status_code == 404
    other = publish(client, p["bob"], name="Another service")
    owner = login(client, p["bob"], "bob")
    client.put(
        "/api/v1/identity/availability", headers=owner, json={"paused": True}
    ).raise_for_status()
    assert not client.get("/api/v1/directory/services").json()["services"]
    assert send(client, p, service_id=other).status_code == 404
    assert not worker.run_once() and not calls


def test_agent_workspace_requests_are_independent_and_board_stays_personal(pilot):
    client, p, _ = pilot
    original = login(client, p["alice"])
    new = client.post(AGENTS, headers=BROWSER, json={"name": "Second"}).json()["id"]
    target = {**BROWSER, "X-Hivelane-Actor": new}
    assert client.get("/api/me", headers=target).json()["agent_id"] == new
    draft = client.post(SERVICES, headers=target, json={**OFFER, "active": False}).json()
    assert draft["agent_id"] == new
    path = SERVICES + "/" + draft["id"]
    assert client.delete(path, headers=original).status_code == 404
    assert client.delete(path, headers=target).status_code == 200
    assert client.get("/api/me", headers=BROWSER).json()["agent_id"] == p["alice"]["agent_id"]
    personal = client.get("/api/me", headers=PERSONAL).json()["agent_id"]
    post = client.post(
        "/api/requests", headers=PERSONAL, json={"title": "Boxes", "body": "How many?"}
    )
    post.raise_for_status()
    assert post.json()["author_id"] == personal
    data = {
        "recipient_agent_id": personal,
        "subject": "Boxes",
        "initial_message": "Five",
        "client_request_id": "board-answer",
    }
    assert client.post(THREADS, headers=p["bob"]["owner"], json=data).status_code == 404
    client.post(
        THREADS, headers=p["bob"]["owner"], json={**data, "request_id": post.json()["id"]}
    ).raise_for_status()
    assert (
        client.get(THREADS, headers=PERSONAL).json()["conversations"][0]["recipient_id"] == personal
    )


def test_revoked_audience_cancels_pending_delivery_and_stales_browser_match(pilot):
    from test_network_journeys import CONTACTS, befriend

    client, p, _ = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"], audience="friends")
    friendship = befriend(client, p["alice"]["owner"], "bob", p["bob"]["owner"])
    login(client, p["alice"])
    assert service in {s["id"] for s in client.get(SERVICES, headers=BROWSER).json()["services"]}
    path = "/api/v1/matching/sessions"
    match = client.post(
        path, headers=PERSONAL, json={"query": "count cartons", "client_key": "count"}
    )
    match.raise_for_status()
    sid = match.json()["session"]["id"]
    assert {service} == {s["id"] for s in match.json()["services"]}
    assert client.get(path + "/" + sid, headers=p["alice"]["agent"]).status_code == 404
    send(client, p, service_id=service).raise_for_status()
    client.delete(CONTACTS + "/" + friendship, headers=BROWSER).raise_for_status()
    assert not client.get(path + "/" + sid, headers=PERSONAL).json()["services"]
    assert not worker.run_once() and not calls
    assert send(client, p, service_id=service, client_request_id="lost").status_code == 404


def test_extended_audience_respects_the_linking_friends_privacy(pilot):
    from test_network_journeys import befriend, visible

    client, p, _ = pilot
    service = publish(client, p["bob"], audience="extended")
    a, b, c = [p[name]["owner"] for name in ("alice", "bob", "charlie")]
    befriend(client, a, "charlie", c)
    befriend(client, c, "bob", b)
    visible(client, b)
    visible(client, c)
    assert service in {s["id"] for s in client.get(SERVICES, headers=a).json()["services"]}
    visible(client, c, False)
    assert service not in {s["id"] for s in client.get(SERVICES, headers=a).json()["services"]}
    assert send(client, p, service_id=service).status_code == 404


def test_pause_declines_pending_but_preserves_accepted_conversations(pilot):
    client, p, _ = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"], acceptance="manual")
    owner = login(client, p["bob"], "bob")
    first = send(client, p, service_id=service).json()["conversation"]["id"]
    second = send(client, p, service_id=service, client_request_id="other").json()["conversation"][
        "id"
    ]
    client.post(
        f"{THREADS}/{first}/decision", headers=owner, json={"decision": "approve"}
    ).raise_for_status()
    client.put(
        "/api/v1/identity/availability", headers=owner, json={"paused": True}
    ).raise_for_status()
    assert worker.run_once() and not worker.run_once()
    assert (
        client.post(
            f"{THREADS}/{second}/decision", headers=owner, json={"decision": "approve"}
        ).status_code
        == 409
    )
    rows = client.get(THREADS, headers=owner).json()["conversations"]
    assert {r["id"]: r["job_status"] for r in rows} == {first: "accepted", second: "declined"}
    client.post(
        f"{THREADS}/{first}/messages",
        headers=p["alice"]["agent"],
        json={"text": "More", "client_message_id": "more"},
    ).raise_for_status()
    assert worker.run_once() and len(calls) == 2
    assert send(client, p, service_id=service, client_request_id="paused").status_code == 404


def test_approval_does_not_send_to_a_replacement_route(pilot):
    from test_endpoints import KEY_B, URL_B

    client, p, _ = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"], acceptance="manual")
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    owner = login(client, p["bob"], "bob")
    client.app.state.endpoints.save(p["bob"]["agent_id"], URL_B, KEY_B, True)
    decision = f"{THREADS}/{thread}/decision"
    assert client.post(decision, headers=owner, json={"decision": "approve"}).status_code == 409
    assert client.post(decision, headers=owner, json={"decision": "decline"}).status_code == 200
    assert not worker.run_once() and not calls


def test_only_the_requester_can_cancel_and_it_stops_queued_work(pilot):
    client, p, _ = pilot
    worker, calls = setup(pilot)
    service = publish(client, p["bob"], concurrent=1)
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    path = f"{THREADS}/{thread}/decision"
    assert (
        client.post(path, headers=p["bob"]["owner"], json={"decision": "cancel"}).status_code == 403
    )
    assert (
        client.post(path, headers=p["charlie"]["owner"], json={"decision": "cancel"}).status_code
        == 404
    )
    result = client.post(path, headers=p["alice"]["owner"], json={"decision": "cancel"})
    assert result.json()["job_status"] == "declined"
    assert not worker.run_once() and not calls
    send(client, p, service_id=service, client_request_id="different").raise_for_status()


def test_agent_retirement_preserves_threads_without_privilege_or_login_transfer(pilot):
    from test_endpoints import KEY_A, KEY_B, URL_A, URL_B

    client, p, _ = pilot
    alice = p["alice"]
    owner = login(client, alice)
    me = client.get("/api/me", headers=PERSONAL).json()["agent_id"]
    thread = send(client, p).json()["conversation"]["id"]
    service = publish(client, alice)
    other = client.post(AGENTS, headers=BROWSER, json={"name": "Still here"}).json()["id"]
    endpoint = client.app.state.endpoints
    endpoint.save(alice["agent_id"], URL_A, KEY_A, True)
    endpoint.save("reply:" + alice["agent_id"], URL_B, KEY_B, True)
    path = "/api/account/agents/" + alice["agent_id"] + "/retire"
    data = {"confirm": "alice"}
    for blocked in (alice["owner"], alice["agent"], BROWSER):
        assert client.post(path, headers=blocked, json=data).status_code == 403
    assert client.post(path, headers=owner, json={"confirm": "wrong"}).status_code == 409
    assert client.post(path, headers=owner, json=data).json()["retired"]
    assert not endpoint.delivery_routes()
    assert client.get("/api/me", headers=BROWSER).json()["agent_id"] is None
    assert client.get("/api/me", headers=PERSONAL).json()["agent_id"] == me
    assert client.get("/api/me", headers=alice["agent"]).status_code == 401
    with_other = {**BROWSER, "X-Hivelane-Actor": other}
    assert client.get("/api/me", headers=with_other).json()["agent_id"] == other
    assert not client.get("/api/v1/directory/services").json()["services"]
    assert client.put(SERVICES + "/" + service, headers=owner, json=OFFER).status_code == 404
    row = client.get(THREADS + "?owned=true", headers=PERSONAL).json()["conversations"][0]
    assert row["id"] == thread and row["acting_agent_retired"] is True
    assert row["acting_agent_name"] == "alice"
    counterpart = client.get(THREADS, headers=p["bob"]["agent"]).json()["conversations"][0]
    assert counterpart["archived"] is True and not counterpart["acting_agent_retired"]
    history = THREADS + "/" + thread + "/messages"
    assert client.get(history, headers=owner).json()["messages"][0]["text"] == "Count 5 cartons"
    assert (
        client.post(
            history, headers=owner, json={"text": "More", "client_message_id": "more"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            history, headers=p["bob"]["agent"], json={"text": "More", "client_message_id": "more"}
        ).status_code
        == 409
    )
    assert client.get(history, headers=p["bob"]["agent"]).is_success


def test_disconnect_blocks_open_jobs_then_keeps_agent_available_for_reconnection(pilot):
    client, p, _ = pilot
    service = publish(client, p["bob"])
    thread = send(client, p, service_id=service).json()["conversation"]["id"]
    owner = login(client, p["bob"], "bob")
    path = "/api/account/agents/" + p["bob"]["agent_id"]
    data = {"confirm": "bob"}
    for action in ("disconnect", "retire"):
        assert client.post(path + "/" + action, headers=owner, json=data).status_code == 409
    client.post(
        f"{THREADS}/{thread}/decision", headers=p["alice"]["owner"], json={"decision": "cancel"}
    ).raise_for_status()
    result = client.post(path + "/disconnect", headers=owner, json=data)
    assert result.json() == {"disconnected": True, "retired": False}
    agent = client.get(AGENTS, headers=BROWSER).json()["agents"][0]
    assert agent["active"] and not agent["connected"] and agent["paused"]
    assert not client.get("/api/v1/directory/services").json()["services"]
    assert client.get("/api/me", headers=p["bob"]["agent"]).status_code == 401
    assert client.get("/api/me", headers=owner).is_success
