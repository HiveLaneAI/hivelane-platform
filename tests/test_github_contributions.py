from test_platform import engine, grant, offering, start


def test_paginated_contributions_require_separate_source_and_field_consent(pilot):
    client, people, _ = pilot
    user, operator = people["alice"], people["bob"]
    base = "/api/v1"
    assert client.get(base + "/sources", headers=user["owner"]).json()["connections"] == []
    other = engine(client, operator)
    created = client.post(
        base + "/sources",
        headers=user["owner"],
        json={"provider": "github", "namespace": "synthetic", "agent_id": user["agent_id"]},
    ).json()
    assert created["connector"] == "github-contributions-v1"
    path = base + "/sources/" + created["id"] + "/github-contributions"
    event = {
        "type": "PushEvent",
        "repo": {"id": 1},
        "actor": {"id": 101},
        "created_at": "1970-01-01T00:00:19Z",
    }
    page = {"next_cursor": "two", "events": [event]}
    batch = {
        "subject": "101",
        "start": 10,
        "end": 20,
        "client_key": "window-one",
        "pages": [
            page,
            page,
            {
                "cursor": "two",
                "events": [
                    event,
                    event | {"repo": {"id": 2}},
                    event | {"repo": {"id": 3}, "created_at": "1970-01-01T00:00:20Z"},
                    event | {"repo": {"id": 4}, "actor": {"id": 102}},
                    event | {"repo": {"id": 5}, "type": "WatchEvent"},
                ],
            },
        ],
    }
    assert client.post(path, headers=operator["owner"], json=batch).status_code == 404
    assert client.post(path, headers=user["agent"], json=batch).status_code == 403
    assert (
        client.post(path, headers=user["owner"], json=batch | {"pages": [page]}).status_code == 400
    )
    assert client.post(path, headers=user["owner"], json=batch).json()["imported"] == 1
    assert client.post(path, headers=user["owner"], json=batch).json()["duplicate"]

    def evidence(identifier):
        return client.get(base + "/data/views/" + identifier, headers=user["agent"]).json()[
            "evidence"
        ]

    assert evidence("reference") == []
    grant(client, user, created["id"], "reference", ["claims.contributed_repositories"])
    assert evidence("reference")[0]["claims"] == {"contributed_repositories": "2"}
    assert evidence(other) == []
    offering(client, operator)
    match = start(client, user)
    invocation = match["invocations"][0]
    grants = client.get(base + "/grants", headers=user["owner"]).json()["grants"]
    assert client.delete(base + "/grants/" + grants[0]["id"], headers=user["owner"]).is_success
    response = client.post(
        base + "/matching/sessions/" + match["session"]["id"] + "/contacts",
        headers=user["agent"],
        json={
            "invocation_id": invocation["id"],
            "conversation": {
                "recipient_agent_id": operator["agent_id"],
                "client_request_id": "denied",
                "subject": "Synthetic",
                "initial_message": "Help with math",
            },
        },
    )
    assert response.status_code == 409
