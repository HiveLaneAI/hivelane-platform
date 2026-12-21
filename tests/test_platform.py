from conftest import CHANGED_PASSWORD, INITIAL_PASSWORD

from hivelane.contracts.indexer_v1 import Candidate, MatchResult
from hivelane.errors import DomainError


def offering(client, person, **overrides):
    response = client.post(
        "/api/v1/services",
        headers=person["agent"],
        json={
            "name": "Calculation",
            "description": "Calculate arithmetic and numbers",
            "tags": ["calculate", "math"],
            "response_seconds": 60,
            **overrides,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def engine(client, person, name="Remote"):
    identifier = client.post(
        "/api/v1/indexers",
        headers=person["owner"],
        json={"name": name, "description": "Synthetic test engine"},
    ).json()["id"]
    client.app.state.indexers.remote.allowed_hosts.add("indexer.example")
    response = client.post(
        f"/api/v1/indexers/{identifier}/versions",
        headers=person["owner"],
        json={
            "version": "1.0.0",
            "endpoint": "https://indexer.example/match",
            "capabilities": ["services"],
        },
    )
    assert response.status_code == 200, response.text
    return identifier


def source(client, person):
    response = client.post(
        "/api/v1/sources",
        headers=person["owner"],
        json={"provider": "manual", "namespace": "sample-app", "agent_id": person["agent_id"]},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def batch():
    return {
        "client_key": "import-one",
        "expected_cursor": None,
        "next_cursor": "1",
        "records": [
            {
                "source_id": "profile-7",
                "version": "1",
                "external_id": "subject-7",
                "observed_at": 1,
                "claims": {"expertise": "Private example experience"},
                "relations": [{"target_external_id": "subject-8", "label": "knows"}],
            }
        ],
    }


def grant(client, person, connection, identifier, fields=None):
    response = client.post(
        "/api/v1/grants",
        headers=person["owner"],
        json={"connection_id": connection, "engine_id": identifier, "fields": fields or ["claims"]},
    )
    assert response.status_code == 200, response.text


def start(client, person, key="match-one", **overrides):
    response = client.post(
        "/api/v1/matching/sessions",
        headers=person["agent"],
        json={"query": "calculate 23 times 17", "client_key": key, **overrides},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_multiple_agents_preserve_token_subject_and_organization_permissions(pilot):
    client, people, _ = pilot
    alice, bob = people["alice"], people["bob"]
    org = client.post(
        "/api/v1/identity/organizations", headers=alice["owner"], json={"name": "Example org"}
    ).json()["id"]
    assert (
        client.post(
            "/api/v1/identity/agents",
            headers=bob["owner"],
            json={"name": "Forbidden", "organization_id": org},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/identity/organizations/{org}/members",
            headers=alice["owner"],
            json={"username": "bob"},
        ).status_code
        == 200
    )
    second = client.post(
        "/api/v1/identity/agents",
        headers=alice["owner"],
        json={"name": "Second", "organization_id": org},
    ).json()["id"]
    assert client.get("/api/me", headers=alice["agent"]).json()["agent_id"] == alice["agent_id"]
    assert (
        client.post(
            "/api/v1/identity/active-agent", headers=bob["owner"], json={"agent_id": second}
        ).status_code
        == 404
    )
    selected = client.post(
        "/api/v1/identity/active-agent", headers=alice["owner"], json={"agent_id": second}
    ).json()["access_token"]
    second_owner = {"Authorization": "Bearer " + selected}
    token = client.post("/api/auth/agent-token", headers=second_owner).json()["access_token"]
    assert (
        client.get("/api/me", headers={"Authorization": "Bearer " + token}).json()["agent_id"]
        == second
    )
    assert client.get("/api/me", headers=alice["agent"]).status_code == 200
    assert (
        client.post(
            "/api/v1/identity/agents", headers=alice["agent"], json={"name": "No"}
        ).status_code
        == 403
    )


def test_provider_account_without_agent_can_register_but_not_impersonate(pilot):
    client, people, _ = pilot
    client.app.state.store.create_account("provider", INITIAL_PASSWORD, None)
    token = client.post(
        "/api/auth/login", json={"username": "provider", "password": INITIAL_PASSWORD}
    ).json()["access_token"]
    changed = client.post(
        "/api/auth/password",
        headers={"Authorization": "Bearer " + token},
        json={"current_password": INITIAL_PASSWORD, "new_password": CHANGED_PASSWORD},
    ).json()["access_token"]
    owner = {"Authorization": "Bearer " + changed}
    assert client.get("/api/me", headers=owner).json()["agent_id"] is None
    assert (
        client.post(
            "/api/v1/indexers",
            headers=owner,
            json={"name": "Provider engine", "description": "Example"},
        ).status_code
        == 200
    )
    assert client.post("/api/auth/agent-token", headers=owner).status_code == 409
    assert client.get("/api/conversations", headers=owner).status_code == 409


def test_sources_scopes_conflicts_cursor_and_revocation(pilot):
    client, people, _ = pilot
    alice, bob = people["alice"], people["bob"]
    a = engine(client, bob)
    b = engine(client, bob, "Second")
    connection = source(client, alice)
    path = f"/api/v1/sources/{connection}/sync"
    assert client.post(path, headers=bob["owner"], json=batch()).status_code == 404
    assert client.post(path, headers=alice["agent"], json=batch()).status_code == 403
    assert client.post(path, headers=alice["owner"], json=batch()).json()["imported"] == 1
    assert client.post(path, headers=alice["owner"], json=batch()).json()["duplicate"]
    conflict = batch()
    conflict["records"][0]["claims"]["expertise"] = "changed"
    assert client.post(path, headers=alice["owner"], json=conflict).status_code == 409
    grant(client, alice, connection, a)
    view = client.get(f"/api/v1/data/views/{a}", headers=alice["agent"]).json()
    assert view["evidence"][0]["claims"]["expertise"] == "Private example experience"
    assert "relations" not in view["evidence"][0]
    assert not client.get(f"/api/v1/data/views/{b}", headers=alice["agent"]).json()["evidence"]
    assert not client.get(f"/api/v1/data/views/{a}", headers=bob["agent"]).json()["evidence"]
    update = batch()
    update["client_key"] = "new"
    update["expected_cursor"] = "1"
    update["next_cursor"] = "2"
    update["records"][0]["version"] = "2"
    update["records"][0]["external_id"] = "different"
    assert client.post(path, headers=alice["owner"], json=update).status_code == 409
    assert client.delete("/api/v1/sources/" + connection, headers=alice["owner"]).status_code == 200
    assert not client.get(f"/api/v1/data/views/{a}", headers=alice["agent"]).json()["evidence"]
    assert client.post(path, headers=alice["owner"], json=batch()).status_code == 409


def test_matching_clarification_constraints_contact_and_feedback(pilot):
    client, people, db = pilot
    alice, bob = people["alice"], people["bob"]
    service = offering(client, bob)
    first = start(client, alice, query="help")
    session = first["session"]["id"]
    assert first["invocations"][-1]["result"]["outcome"] == "clarification"
    assert (
        client.get(f"/api/v1/matching/sessions/{session}", headers=bob["agent"]).status_code == 404
    )
    turn = {"text": "calculate 23 times 17", "client_key": "clarify-one"}
    result = client.post(
        f"/api/v1/matching/sessions/{session}/turns", headers=alice["agent"], json=turn
    ).json()
    invocation = result["invocations"][-1]
    assert invocation["result"]["candidates"][0]["service_id"] == service["id"]
    repeated = client.post(
        f"/api/v1/matching/sessions/{session}/turns", headers=alice["agent"], json=turn
    ).json()
    assert len(repeated["invocations"]) == 2
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    payload = {
        "invocation_id": invocation["id"],
        "conversation": {
            "service_id": service["id"],
            "recipient_agent_id": bob["agent_id"],
            "subject": "Math",
            "initial_message": "23*17",
            "client_request_id": "chosen-one",
        },
    }
    path = f"/api/v1/matching/sessions/{session}/contacts"
    contacted = client.post(path, headers=alice["agent"], json=payload)
    assert contacted.status_code == 200, contacted.text
    conversation = contacted.json()["conversation"]["id"]
    assert client.post(path, headers=alice["agent"], json=payload).json()["duplicate"]
    assert (
        client.post(
            "/api/v1/evaluations",
            headers=alice["agent"],
            json={"kind": "routing", "subject_id": session, "value": {"helpful": True}},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/evaluations",
            headers=bob["agent"],
            json={"kind": "routing", "subject_id": session, "value": {}},
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/conversations/{conversation}/observations", headers=alice["agent"]
        ).status_code
        == 200
    )
    miss = start(client, alice, key="deadline", constraints={"response_seconds": 10})
    assert miss["invocations"][-1]["result"]["outcome"] == "no_match"


def publish(client, person, identifier):
    path = f"/api/v1/indexers/{identifier}/versions/1.0.0"
    assert client.post(path + "/test", headers=person["owner"]).status_code == 200
    assert client.put(path, headers=person["owner"], json={"state": "published"}).status_code == 200


def test_remote_lifecycle_consent_revocation_and_diagnostics(pilot, monkeypatch):
    client, people, db = pilot
    alice, bob = people["alice"], people["bob"]
    service = offering(client, bob)
    identifier = engine(client, bob)
    from hivelane.engines.reference.engine import ReferenceEngine

    calls = []

    def remote(endpoint, token, request):
        calls.append(request)
        return ReferenceEngine().match(request)

    monkeypatch.setattr(client.app.state.indexers.remote, "match", remote)
    path = f"/api/v1/indexers/{identifier}/versions/1.0.0"
    assert client.put(path, headers=bob["owner"], json={"state": "published"}).status_code == 409
    publish(client, bob, identifier)
    assert (
        client.post(
            "/api/v1/matching/sessions",
            headers=alice["agent"],
            json={
                "query": "calculate numbers",
                "engine_id": identifier,
                "client_key": "without-consent",
            },
        ).status_code
        == 403
    )
    result = start(client, alice, engine_id=identifier, allow_remote=True)
    assert result["invocations"][-1]["result"]["candidates"][0]["service_id"] == service["id"]
    repeated = start(client, alice, engine_id=identifier, allow_remote=True)
    assert repeated["session"]["id"] == result["session"]["id"] and len(calls) == 2
    diag = client.get(f"/api/v1/indexers/{identifier}/diagnostics", headers=bob["owner"]).json()
    assert "original_query" not in str(diag)
    assert (
        client.get(f"/api/v1/indexers/{identifier}/diagnostics", headers=alice["owner"]).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/v1/indexers/{identifier}/availability",
            headers=bob["owner"],
            json={"status": "paused"},
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/matching/sessions/" + result["session"]["id"], headers=alice["agent"]
        ).json()["invocations"][-1]["status"]
        == "stale"
    )


def test_remote_result_rejected_after_midflight_revocation_and_unknown_candidates(
    pilot, monkeypatch
):
    client, people, _ = pilot
    alice, bob = people["alice"], people["bob"]
    service = offering(client, bob)
    identifier = engine(client, bob)
    from hivelane.engines.reference.engine import ReferenceEngine

    monkeypatch.setattr(
        client.app.state.indexers.remote, "match", lambda e, t, r: ReferenceEngine().match(r)
    )
    publish(client, bob, identifier)
    connection = source(client, alice)
    client.post(f"/api/v1/sources/{connection}/sync", headers=alice["owner"], json=batch())
    grant(client, alice, connection, identifier)

    def revoke(endpoint, token, request):
        assert request.data["evidence"]
        client.app.state.evidence.revoke(
            client.app.state.auth.authenticate(alice["agent"]["Authorization"][7:]).account_id,
            connection,
        )
        return ReferenceEngine().match(request)

    monkeypatch.setattr(client.app.state.indexers.remote, "match", revoke)
    result = start(client, alice, engine_id=identifier, allow_remote=True)
    assert result["invocations"][-1]["status"] == "failed"
    assert result["invocations"][-1]["result"] is None
    monkeypatch.setattr(
        client.app.state.indexers.remote,
        "match",
        lambda e, t, r: MatchResult(
            outcome="recommendations",
            candidates=[
                Candidate(agent_id="forged", service_id=service["id"], score=1, reasons=["forged"])
            ],
        ),
    )
    result = start(client, alice, key="forged", engine_id=identifier, allow_remote=True)
    assert result["invocations"][-1]["status"] == "failed"


def test_remote_network_boundary_and_failed_invocation_do_not_contact(pilot, monkeypatch):
    client, people, db = pilot
    alice, bob = people["alice"], people["bob"]
    identifier = engine(client, bob)
    remote = client.app.state.indexers.remote
    import pytest

    for url in (
        "http://indexer.example/match",
        "https://127.0.0.1/match",
        "https://indexer.example/match?token=secret",
        "https://user:secret@indexer.example/match",
        "https://unapproved.example/match",
    ):
        with pytest.raises(DomainError):
            remote.validate(url)
    from hivelane.engines.reference.engine import ReferenceEngine

    monkeypatch.setattr(remote, "match", lambda e, t, r: ReferenceEngine().match(r))
    publish(client, bob, identifier)

    def fail(*args):
        raise DomainError(502, "Indexer unavailable")

    monkeypatch.setattr(remote, "match", fail)
    result = start(client, alice, engine_id=identifier, allow_remote=True)
    assert result["invocations"][-1]["status"] == "failed"
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM messages").fetchone()[0] == 0


def test_import_version_history_deletion_and_withdrawn_services(pilot):
    client, people, db = pilot
    alice, bob = people["alice"], people["bob"]
    connection = source(client, alice)
    path = f"/api/v1/sources/{connection}/sync"
    first = batch()
    assert client.post(path, headers=alice["owner"], json=first).status_code == 200
    second = batch()
    second.update(client_key="delete", expected_cursor="1", next_cursor="2")
    second["records"][0].update(version="2", observed_at=2, deleted=True)
    assert client.post(path, headers=alice["owner"], json=second).status_code == 200
    grant(client, alice, connection, "reference")
    assert not client.get("/api/v1/data/views/reference", headers=alice["agent"]).json()["evidence"]
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM source_record_history").fetchone()[0] == 2
    service = offering(client, bob)
    matched = start(client, alice)
    assert matched["invocations"][-1]["result"]["candidates"]
    update = {k: service[k] for k in ("name", "description", "tags", "response_seconds")}
    update["active"] = False
    assert (
        client.put(
            "/api/v1/services/" + service["id"], headers=bob["agent"], json=update
        ).status_code
        == 200
    )
    session = matched["session"]["id"]
    read = client.get("/api/v1/matching/sessions/" + session, headers=alice["agent"]).json()
    assert read["invocations"][-1]["status"] == "stale"
    assert read["invocations"][-1]["result"] is None


def test_interrupted_invocation_is_not_silently_reexecuted(pilot):
    client, people, db = pilot
    result = start(client, people["alice"])
    identifier = result["invocations"][-1]["id"]
    with db.connect() as c:
        c.execute(
            "UPDATE matching_invocations SET status='running',result=NULL,lease_until=0 WHERE id=?",
            (identifier,),
        )
    repeated = start(client, people["alice"])
    assert repeated["invocations"][-1]["status"] == "failed"
    assert repeated["invocations"][-1]["error"] == "interrupted"
    assert len(repeated["invocations"]) == 1


def test_reference_keeps_three_distinct_agents_with_multiple_offerings():
    from hivelane.contracts.indexer_v1 import MatchRequest
    from hivelane.engines.reference.engine import ReferenceEngine

    services = []
    for i, agent in enumerate(["one", "one", "one", "two", "three"]):
        services.append(
            {
                "id": str(i),
                "agent_id": agent,
                "name": "Math",
                "description": "calculate numbers",
                "tags": ["calculate"],
                "response_seconds": 5,
            }
        )
    response = ReferenceEngine().match(
        MatchRequest(
            invocation_id="unique",
            original_query="calculate numbers",
            turns=[],
            data={"agents": [{"id": x} for x in ["one", "two", "three"]], "services": services},
        )
    )
    assert len(response.candidates) == 3
    assert {c.agent_id for c in response.candidates} == {"one", "two", "three"}


def test_revoking_and_regranting_evidence_does_not_revalidate_old_snapshot(pilot):
    client, people, _ = pilot
    alice, bob = people["alice"], people["bob"]
    offering(client, bob)
    connection = source(client, alice)
    client.post(f"/api/v1/sources/{connection}/sync", headers=alice["owner"], json=batch())
    grant(client, alice, connection, "reference")
    old = start(client, alice)
    assert old["invocations"][-1]["status"] == "completed"
    identifier = client.get("/api/v1/grants", headers=alice["owner"]).json()["grants"][0]["id"]
    assert client.delete("/api/v1/grants/" + identifier, headers=alice["owner"]).status_code == 200
    grant(client, alice, connection, "reference")
    current = client.get(
        "/api/v1/matching/sessions/" + old["session"]["id"], headers=alice["agent"]
    ).json()
    assert current["invocations"][-1]["status"] == "stale"
    assert current["invocations"][-1]["result"] is None


def test_remote_matching_tracks_returned_records_during_indexing(pilot, monkeypatch):
    from hivelane.engines.reference.engine import ReferenceEngine

    client, people, _ = pilot
    alice, bob = people["alice"], people["bob"]
    service = offering(client, bob)
    identifier = engine(client, bob)
    remote = client.app.state.indexers.remote
    monkeypatch.setattr(remote, "match", lambda e, t, r: ReferenceEngine().match(r))
    publish(client, bob, identifier)

    def change_directory(endpoint, token, request):
        result = ReferenceEngine().match(request)
        # A new offer from the same Worker was never part of the result.
        offering(client, bob, name="Editing", description="Edit audio", tags=["audio"])
        return result

    monkeypatch.setattr(remote, "match", change_directory)
    matched = start(client, alice, engine_id=identifier, allow_remote=True)
    invocation = matched["invocations"][-1]
    assert invocation["status"] == "completed"
    assert [s["id"] for s in matched["services"]] == [service["id"]]

    def change_offer(endpoint, token, request):
        result = ReferenceEngine().match(request)
        update = {k: service[k] for k in ("name", "description", "tags", "response_seconds")}
        update["description"] = "Changed while the Indexer was working"
        client.put(
            "/api/v1/services/" + service["id"], headers=bob["agent"], json=update
        ).raise_for_status()
        return result

    monkeypatch.setattr(remote, "match", change_offer)
    changed = start(client, alice, key="changed-offer", engine_id=identifier, allow_remote=True)
    assert changed["invocations"][-1]["status"] == "failed"
    assert changed["invocations"][-1]["result"] is None
    read = client.get(
        "/api/v1/matching/sessions/" + matched["session"]["id"], headers=alice["agent"]
    ).json()
    assert read["invocations"][-1]["status"] == "stale"
    assert not read["services"]


def test_public_directory_only_contains_published_services(pilot):
    client, people, db = pilot
    alice, bob, charlie = people["alice"], people["bob"], people["charlie"]
    shown = offering(client, alice, name="Kiro Math")
    draft = offering(client, alice, name="Secret draft", active=False)
    offering(client, bob, name="Offline")
    old = offering(client, charlie, name="Imported profile")
    with db.connect() as c:
        c.execute("UPDATE agents SET active=0 WHERE id=?", (bob["agent_id"],))
        c.execute("UPDATE services SET origin='legacy_profile' WHERE id=?", (old["id"],))
    url = "/api/v1/directory/services"
    for headers in ({}, alice["owner"], charlie["agent"]):
        response = client.get(url, headers=headers)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        [row] = response.json()["services"]
        assert set(row) == {
            "id",
            "name",
            "agent_id",
            "agent_name",
            "description",
            "tags",
            "response_seconds",
            "specialist",
        }
        assert row["id"] == shown["id"]
        assert row["name"] == "Kiro Math"
        assert row["tags"] == ["calculate", "math"]
    assert client.get("/api/v1/services").status_code == 401
    request = {
        "recipient_agent_id": alice["agent_id"],
        "subject": "Kiro Math",
        "initial_message": "What is 37 times 19 plus 8?",
        "client_request_id": "guest-test",
    }
    assert client.post("/api/conversations", json=request).status_code == 401
    managed = client.get("/api/v1/services", headers=alice["owner"]).json()["services"]
    assert draft["id"] in {row["id"] for row in managed}
    with db.connect() as c:
        c.execute("UPDATE services SET active=0 WHERE id=?", (shown["id"],))
    assert client.get(url).json() == {"services": []}
