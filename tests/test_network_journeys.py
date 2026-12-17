"""Owner-visible outcomes across friendships, network discovery and Agent conversations."""

from concurrent.futures import ThreadPoolExecutor

from conftest import CHANGED_PASSWORD, INITIAL_PASSWORD
from test_platform import offering, start

CONTACTS = "/api/account/contacts"
NETWORK = "/api/account/network"


def read(client, path, owner):
    response = client.get(path, headers=owner)
    response.raise_for_status()
    return response.json()


def invite(client, sender, username):
    response = client.post(CONTACTS, headers=sender, json={"target": username})
    assert response.status_code == 204, response.text
    return next(
        item["id"] for item in read(client, CONTACTS, sender)["sent"] if item["target"] == username
    )


def befriend(client, sender, username, recipient):
    key = invite(client, sender, username)
    assert client.post(f"{CONTACTS}/{key}/accept", headers=recipient).status_code == 204
    return key


def visible(client, owner, value=True):
    assert (
        client.put(NETWORK + "/visibility", headers=owner, json={"visible": value}).status_code
        == 204
    )


def extra_owner(client, name):
    client.app.state.store.create_account(name, INITIAL_PASSWORD, name)
    token = client.post(
        "/api/auth/login", json={"username": name, "password": INITIAL_PASSWORD}
    ).json()["access_token"]
    changed = client.post(
        "/api/auth/password",
        headers={"Authorization": "Bearer " + token},
        json={"current_password": INITIAL_PASSWORD, "new_password": CHANGED_PASSWORD},
    )
    return {"Authorization": "Bearer " + changed.json()["access_token"]}


def second_agent(client, owner):
    identifier = client.post(
        "/api/v1/identity/agents", headers=owner, json={"name": "Pricing desk"}
    ).json()["id"]
    token = client.post(
        "/api/v1/identity/active-agent", headers=owner, json={"agent_id": identifier}
    ).json()["access_token"]
    agent = client.post(
        "/api/auth/agent-token", headers={"Authorization": "Bearer " + token}
    ).json()["access_token"]
    return {"agent_id": identifier, "agent": {"Authorization": "Bearer " + agent}}


def test_invitation_lifecycle_and_crossed_requests(pilot):
    client, people, _ = pilot
    a, b, outsider = [people[k]["owner"] for k in ("alice", "bob", "charlie")]
    assert client.post(CONTACTS, headers=a, json={"target": "alice"}).status_code == 422
    empty = {"contacts": [], "sent": [], "received": []}
    for remover in (a, b):
        key = invite(client, a, "bob")
        assert read(client, CONTACTS, b)["received"][0]["id"] == key
        assert client.post(f"{CONTACTS}/{key}/accept", headers=outsider).status_code == 404
        assert client.delete(f"{CONTACTS}/{key}", headers=remover).status_code == 204
        assert read(client, CONTACTS, a) == read(client, CONTACTS, b) == empty

    def send(args):
        sender, target = args
        return client.post(CONTACTS, headers=sender, json={"target": target}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(send, [(a, "bob"), (b, "alice")])) == [204, 409]
    recipient = a if read(client, CONTACTS, a)["received"] else b
    key = read(client, CONTACTS, recipient)["received"][0]["id"]
    for _ in range(2):
        assert client.post(f"{CONTACTS}/{key}/accept", headers=recipient).status_code == 204
    for name, peer in [("alice", "bob"), ("bob", "alice")]:
        token = client.post(
            "/api/auth/login", json={"username": name, "password": CHANGED_PASSWORD}
        ).json()["access_token"]
        listing = read(client, CONTACTS, {"Authorization": "Bearer " + token})
        assert not listing["sent"] and not listing["received"]
        assert [friend["username"] for friend in listing["contacts"]] == [peer]
    assert client.delete(f"{CONTACTS}/{key}", headers=b).status_code == 204
    assert client.get(NETWORK + "/members/bob", headers=a).status_code == 404
    assert invite(client, a, "bob") != key
    assert read(client, CONTACTS, a)["contacts"] == []


def test_two_paths_third_degree_and_friendship_revocation(pilot):
    client, p, _ = pilot
    a, b, c = [p[k]["owner"] for k in ("alice", "bob", "charlie")]
    d, e = extra_owner(client, "dana"), extra_owner(client, "evan")
    for owner in (b, c, d, e):
        visible(client, owner)
    befriend(client, a, "bob", b)
    bc = befriend(client, b, "charlie", c)
    befriend(client, c, "evan", e)
    befriend(client, a, "dana", d)
    befriend(client, d, "charlie", c)

    def via():
        return [(r["username"], sorted(r["via"])) for r in read(client, NETWORK, a)["suggestions"]]

    assert via() == [("charlie", ["bob", "dana"])]
    assert client.get(NETWORK + "/members/evan", headers=a).status_code == 404
    direct = befriend(client, a, "charlie", c)
    assert "charlie" not in dict(via())
    assert client.delete(f"{CONTACTS}/{direct}", headers=a).status_code == 204
    assert via() == [("charlie", ["bob", "dana"])]
    visible(client, d, False)
    assert via() == [("charlie", ["bob"])]
    assert client.delete(f"{CONTACTS}/{bc}", headers=c).status_code == 204
    assert via() == []
    assert client.get(NETWORK + "/members/charlie", headers=a).status_code == 404


def test_friends_read_profile_edits_service_edits_and_catalog_independently(pilot):
    client, people, db = pilot
    a, b, x = [people[k]["owner"] for k in ("alice", "bob", "charlie")]
    key = befriend(client, a, "bob", b)
    profile = NETWORK + "/members/bob"
    first = offering(client, people["bob"])
    other = offering(client, people["bob"], name="Forecast", description="Original")
    desk = second_agent(client, b)
    draft = offering(client, desk, active=False)
    unrelated = offering(client, people["charlie"])
    assert read(client, NETWORK, a)["workers"] == {}
    assert {s["id"] for s in read(client, profile, a)["services"]} == {first["id"], other["id"]}
    visible(client, b)
    for name, bio in [("Bob", "Product advisor"), ("River", "Enterprise pricing"), ("River", "")]:
        assert (
            client.put(
                "/api/account/profile", headers=b, json={"display_name": name, "bio": bio}
            ).status_code
            == 200
        )
        assert read(client, CONTACTS, a)["contacts"][0]["display_name"] == name
        assert read(client, profile, a)["bio"] == bio
        assert read(client, profile, a)["display_name"] == name
        assert client.get(profile, headers=x).status_code == 404
    assert read(client, NETWORK, a)["workers"] == {people["bob"]["agent_id"]: "River"}
    catalog = {s["id"] for s in read(client, "/api/v1/services", a)["services"]}
    assert {first["id"], other["id"], unrelated["id"]} <= catalog and draft["id"] not in catalog

    def update(service, **changes):
        fields = {
            k: service[k] for k in ("name", "description", "tags", "response_seconds", "active")
        }
        result = client.put(
            "/api/v1/services/" + service["id"],
            headers=people["bob"]["agent"],
            json=fields | changes,
        )
        result.raise_for_status()

    update(other, description="Revised forecast")
    member = read(client, profile, a)
    assert member["bio"] == ""
    assert {s["id"]: s["description"] for s in member["services"]} == {
        first["id"]: first["description"],
        other["id"]: "Revised forecast",
    }
    update(first, active=False)
    assert [s["id"] for s in read(client, profile, a)["services"]] == [other["id"]]
    assert read(client, NETWORK, a)["workers"]
    update(other, active=False)
    assert not read(client, profile, a)["services"] and not read(client, NETWORK, a)["workers"]
    update(other, active=True)
    # Seed operator deactivation, then observe the result through each public API.
    with db.connect() as con:
        con.execute("UPDATE agents SET active=0 WHERE id=?", (people["bob"]["agent_id"],))
    assert not read(client, profile, a)["services"] and not read(client, NETWORK, a)["workers"]
    assert read(client, CONTACTS, a)["contacts"][0]["id"] == key


def test_friends_only_worker_revokes_access_after_unfriending(pilot):
    client, people, _ = pilot
    a, b, c = [people[k]["owner"] for k in ("alice", "bob", "charlie")]
    for owner in (a, b, c):
        visible(client, owner)
    befriend(client, a, "charlie", c)
    befriend(client, c, "bob", b)
    service = offering(client, people["bob"], audience="friends")
    member = NETWORK + "/members/bob"

    def service_ids(path, viewer):
        return {row["id"] for row in read(client, path, viewer)["services"]}

    def check(viewer, *, direct):
        network = read(client, NETWORK, viewer)
        assert (service["agent_id"] in network["workers"]) is direct
        assert (service["id"] in service_ids(member, viewer)) is direct
        assert (service["id"] in service_ids("/api/v1/services", viewer)) is direct
        assert read(client, member, viewer)["bio"] == ("Audio editor" if direct else "")

    client.put(
        "/api/account/profile", headers=b, json={"display_name": "Bob", "bio": "Audio editor"}
    ).raise_for_status()
    assert service["id"] not in service_ids("/api/v1/directory/services", {})
    check(a, direct=False)
    request = invite(client, a, "bob")
    check(a, direct=False)
    client.post(f"{CONTACTS}/{request}/accept", headers=b).raise_for_status()
    check(a, direct=True)
    check(c, direct=True)

    client.delete(f"{CONTACTS}/{request}", headers=a).raise_for_status()
    # Bob is still discoverable via Charlie, but friendship privileges are gone.
    assert read(client, NETWORK, a)["suggestions"] == [
        {"username": "bob", "display_name": "Bob", "via": ["charlie"]}
    ]
    check(a, direct=False)
    check(c, direct=True)


def test_chosen_worker_only_and_private_thread_after_withdrawal(pilot):
    client, p, _ = pilot
    alice, bob, charlie = [p[k] for k in ("alice", "bob", "charlie")]
    sibling = second_agent(client, bob["owner"])
    offering(client, sibling)
    service = offering(client, bob)
    befriend(client, alice["owner"], "bob", bob["owner"])
    befriend(client, bob["owner"], "charlie", charlie["owner"])
    for member in (bob, charlie, alice):
        visible(client, member["owner"])
    assert read(client, NETWORK + "/members/alice", charlie["owner"])
    outsider = extra_owner(client, "dana")
    found = start(client, alice)
    invocation = found["invocations"][-1]
    path = "/api/v1/matching/sessions/" + found["session"]["id"] + "/contacts"
    assert {c["agent_id"] for c in invocation["result"]["candidates"]} >= {
        bob["agent_id"],
        sibling["agent_id"],
    }
    assert all(
        not read(client, "/api/agent/inbox", actor["agent"])["messages"] for actor in (bob, sibling)
    )
    payload = {
        "invocation_id": invocation["id"],
        "conversation": {
            "service_id": service["id"],
            "recipient_agent_id": bob["agent_id"],
            "subject": "Pilot forecasts",
            "initial_message": "Which pilots converted?",
            "client_request_id": "first",
        },
    }
    created = client.post(path, headers=alice["agent"], json=payload)
    created.raise_for_status()
    thread = "/api/conversations/" + created.json()["conversation"]["id"] + "/messages"
    assert len(read(client, "/api/agent/inbox", bob["agent"])["messages"]) == 1
    assert not read(client, "/api/agent/inbox", sibling["agent"])["messages"]
    for headers in (charlie["owner"], charlie["agent"], outsider, sibling["agent"]):
        assert client.get(thread, headers=headers).status_code == 404
        assert (
            client.post(
                thread, headers=headers, json={"text": "Private", "client_message_id": "excluded"}
            ).status_code
            == 404
        )
    fields = {k: service[k] for k in ("name", "description", "tags")}
    client.put(
        "/api/v1/services/" + service["id"], headers=bob["agent"], json=fields | {"active": False}
    ).raise_for_status()
    payload["conversation"]["client_request_id"] = "stale"
    assert client.post(path, headers=alice["agent"], json=payload).status_code == 409
    assert len(read(client, thread, bob["agent"])["messages"]) == 1
    assert len(read(client, "/api/agent/inbox", bob["agent"])["messages"]) == 1


def test_matching_preference_is_per_friend_and_per_owner(pilot):
    client, p, _ = pilot
    a, b = p["alice"]["owner"], p["bob"]["owner"]
    key = befriend(client, a, "bob", b)
    before = read(client, NETWORK, a)
    for flag in (True, False):
        client.put(
            f"{CONTACTS}/{key}", headers=a, json={"use_for_matching": flag}
        ).raise_for_status()
        assert read(client, CONTACTS, a)["contacts"][0]["use_for_matching"] is flag
        assert read(client, CONTACTS, b)["contacts"][0]["use_for_matching"] is False
        assert read(client, NETWORK, a) == before
        assert read(client, NETWORK + "/members/bob", a)["sources"] == []


def test_two_interleaved_tasks_keep_their_own_three_replies_after_login(pilot):
    client, p, _ = pilot
    a, b = p["alice"]["owner"], p["bob"]["agent"]
    tasks = {}
    for topic in ("pricing", "retention"):
        response = client.post(
            "/api/conversations",
            headers=a,
            json={
                "recipient_agent_id": p["bob"]["agent_id"],
                "subject": topic,
                "initial_message": topic + "-0",
                "client_request_id": topic,
            },
        )
        response.raise_for_status()
        tasks[topic] = response.json()["conversation"]["id"]
    for turn in range(3):
        for topic, identifier in tasks.items():
            history = f"/api/conversations/{identifier}/messages"
            if turn:
                client.post(
                    history,
                    headers=a,
                    json={"text": f"{topic}-{turn}", "client_message_id": f"{topic}-{turn}"},
                ).raise_for_status()
            message = read(client, history, b)["messages"][-1]
            inbox = read(client, "/api/agent/inbox", b)["messages"]
            request = next(row for row in inbox if row["id"] == message["id"])
            assert request["conversation_id"] == identifier
            assert request["text"] == f"{topic}-{turn}"
            result = client.post(
                "/api/agent/replies",
                headers=b,
                json={"request_id": request["request_id"], "result": f"answer-{topic}-{turn}"},
            )
            result.raise_for_status()
            assert result.json()["message"]["in_reply_to_message_id"] == request["id"]
    a = {
        "Authorization": "Bearer "
        + client.post(
            "/api/auth/login", json={"username": "alice", "password": CHANGED_PASSWORD}
        ).json()["access_token"]
    }
    for topic, identifier in tasks.items():
        rows = read(client, f"/api/conversations/{identifier}/messages", a)["messages"]
        expected = [text for i in range(3) for text in (f"{topic}-{i}", f"answer-{topic}-{i}")]
        assert [row["text"] for row in rows] == expected
        assert all(row["conversation_id"] == identifier for row in rows)
