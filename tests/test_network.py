from test_platform import offering


def test_network_requires_permission_on_both_hops_and_only_lists_published_workers(pilot):
    client, people, _ = pilot
    alice, bob, charlie = (people[name]["owner"] for name in ("alice", "bob", "charlie"))
    contacts = "/api/account/contacts"
    network = "/api/account/network"

    def invite(sender, target):
        assert client.post(contacts, headers=sender, json={"target": target}).status_code == 204

    def accept(recipient):
        request = client.get(contacts, headers=recipient).json()["received"][0]["id"]
        assert client.post(f"{contacts}/{request}/accept", headers=recipient).status_code == 204

    def share(member, enabled):
        assert (
            client.put(
                network + "/visibility", headers=member, json={"visible": enabled}
            ).status_code
            == 204
        )

    def view():
        return client.get(network, headers=alice).json()

    assert client.get(network, headers=people["alice"]["agent"]).status_code == 403
    invite(alice, "@bob")
    accept(bob)
    invite(bob, "@charlie")
    share(bob, True)
    share(charlie, True)
    assert view()["suggestions"] == []  # A pending request is not a friendship.
    accept(charlie)
    assert view()["suggestions"] == [
        {"username": "charlie", "display_name": "charlie", "via": ["bob"]},
    ]
    assert view()["workers"] == {}
    service = offering(client, people["charlie"])
    assert view()["workers"] == {people["charlie"]["agent_id"]: "charlie"}
    share(bob, False)
    assert view()["suggestions"] == [] and view()["workers"] == {}
    share(bob, True)
    share(charlie, False)
    assert view()["suggestions"] == [] and view()["workers"] == {}
    share(charlie, True)
    invite(alice, "@charlie")
    assert view()["suggestions"] == []
    assert view()["workers"] == {people["charlie"]["agent_id"]: "charlie"}
    update = {key: service[key] for key in ("name", "description", "tags", "response_seconds")}
    update["active"] = False
    assert (
        client.put(
            "/api/v1/services/" + service["id"], headers=people["charlie"]["agent"], json=update
        ).status_code
        == 200
    )
    assert view()["workers"] == {}


def test_member_profile_checks_relationship_on_each_read_and_lists_only_published_services(pilot):
    client, people, _ = pilot
    alice, bob = (people[name]["owner"] for name in ("alice", "bob"))
    path = "/api/account/network/members/bob"
    assert client.get(path, headers=alice).status_code == 404
    assert client.get(path, headers=people["bob"]["agent"]).status_code == 403
    assert (
        client.post("/api/account/contacts", headers=alice, json={"target": "@bob"}).status_code
        == 204
    )
    assert client.get(path, headers=alice).status_code == 404
    assert client.get("/api/account/network/members/alice", headers=bob).status_code == 200
    request = client.get("/api/account/contacts", headers=bob).json()["received"][0]["id"]
    assert client.post(f"/api/account/contacts/{request}/accept", headers=bob).status_code == 204
    assert (
        client.put(
            "/api/account/profile",
            headers=bob,
            json={"display_name": "River", "bio": "I study design."},
        ).status_code
        == 200
    )
    service = offering(client, people["bob"])
    offering(client, people["bob"], name="Unpublished", active=False)
    profile = client.get(path, headers=alice).json()
    assert profile["display_name"] == "River" and profile["bio"] == "I study design."
    assert list(s["id"] for s in profile["services"]) == [service["id"]]
    assert profile["sources"] == []
    assert set(profile) == {"username", "display_name", "bio", "photo_url", "services", "sources"}
    assert client.delete(f"/api/account/contacts/{request}", headers=bob).status_code == 204
    assert client.get(path, headers=alice).status_code == 404
