import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from hivelane.adapters.google_people import CONTACTS_SCOPE, PEOPLE, TOKEN, USERINFO
from hivelane.bootstrap import create_app
from hivelane.config import Settings
from hivelane.connectors.google_contacts import DAY, INACTIVITY, GoogleContactSync
from hivelane.errors import DomainError
from hivelane.infrastructure.backups import create_backup, verify_backup

BROWSER = {"X-Hivelane-Client": "browser"}


@pytest.fixture
def enabled(tmp_path, monkeypatch):
    async def wait_for_shutdown(self, stopped):
        await stopped.wait()

    monkeypatch.setattr(GoogleContactSync, "run", wait_for_shutdown)
    app = create_app(
        Settings(
            data_dir=tmp_path,
            google_profile_origin="https://test.example",
            google_profile_client_id="fixture",
            google_profile_client_secret="fixture-secret",
        )
    )
    owner = app.state.google_import
    grant = "synthetic-refresh-credential"
    contacts = ["first@example.invalid"]
    calls, revoked = [], []

    def google(url, *, token=None, data=None):
        if url == TOKEN:
            calls.append(data["grant_type"])
            result = {"access_token": "transient-token", "scope": "profile email " + CONTACTS_SCOPE}
            if data["grant_type"] == "refresh_token":
                assert data["refresh_token"] == grant
            else:
                result["refresh_token"] = grant
            return result
        assert token == "transient-token"
        if url == USERINFO:
            return {"email_verified": True, "email": "owner@gmail.com"}
        if url.startswith(PEOPLE + "/connections?"):
            return {"connections": [{"emailAddresses": [{"value": email}]} for email in contacts]}
        assert url.startswith(PEOPLE + "?")
        return {"names": [{"displayName": "Owner"}]}

    monkeypatch.setattr(owner.provider, "request", google)
    monkeypatch.setattr(owner.provider, "revoke", lambda token: revoked.append(token) or True)
    with TestClient(app, base_url="https://test.example", headers=BROWSER) as client:
        app.state.store.create_account("owner", "original-password", "Owner")
        login = app.state.auth.login("owner", "original-password")
        principal = app.state.auth.authenticate(login["access_token"])
        app.state.auth.change_password(principal, "original-password", "changed-test-password")
        client.post(
            "/api/auth/login", json={"username": "owner", "password": "changed-test-password"}
        ).raise_for_status()
        start = client.post("/api/account/google/start", json={"include_contacts": True}).json()
        query = parse_qs(urlsplit(start["authorization_url"]).query)
        assert query["access_type"] == ["offline"]
        assert "consent" in query["prompt"][0].split()
        client.post(
            "/api/account/google/complete", json={"code": "fake", "state": query["state"][0]}
        ).raise_for_status()
        yield client, owner, principal.account_id, contacts, calls, revoked


def cache_state(owner, account, *, age=None, inactivity=None):
    with owner.database.connect() as c:
        owner.sync.attach(c)
        if age is not None:
            c.execute(
                "UPDATE contacts_cache.imports SET synced_at=? WHERE account_id=?",
                (time.time() - age, account),
            )
        if inactivity is not None:
            c.execute(
                "UPDATE contacts_cache.imports SET last_visit=? WHERE account_id=?",
                (time.time() - inactivity, account),
            )
        return c.execute(
            "SELECT * FROM contacts_cache.imports WHERE account_id=?", (account,)
        ).fetchone()


def test_cookie_return_replaces_only_complete_version_and_excludes_cache_from_backup(
    enabled, tmp_path
):
    client, owner, account, emails, calls, revoked = enabled
    cache = owner.sync
    before = cache_state(owner, account, age=DAY - 60)
    assert b"synthetic-refresh-credential" not in before["credential"]
    assert client.get("/api/auth/session").json()["authenticated"]
    assert not cache.process_one()
    emails[:] = ["second@example.invalid"]
    cache_state(owner, account, age=DAY + 1)
    for _ in range(2):
        client.get("/api/auth/session").raise_for_status()
    assert cache.process_one() and not cache.process_one()
    row = cache_state(owner, account)
    assert json.loads(row["fingerprints"]) == [cache.fingerprint(account, emails[0])]
    assert calls == ["authorization_code", "refresh_token"]
    dest = tmp_path / "backup"
    create_backup(owner.database.path, dest)
    verify_backup(dest)
    primary = (dest / "hivelane.sqlite3").read_bytes()
    assert (
        row["credential"] not in primary
        and cache.fingerprint(account, emails[0]).encode() not in primary
    )
    assert not (dest / cache.path.name).exists()
    client.delete("/api/account/google/contacts").raise_for_status()
    info = client.get("/api/account/google").json()
    assert not info["sync_active"] and not info["imported"]["contacts_included"]
    assert info["imported"]["display_name"] == "Owner"
    client.get("/api/auth/session").raise_for_status()
    assert cache_state(owner, account) is None and not cache.process_one()
    assert revoked == ["synthetic-refresh-credential"]
    client.delete("/api/account/google").raise_for_status()
    assert client.get("/api/account/google").json()["imported"] is None


def test_failed_page_keeps_previous_and_delete_wins_over_inflight_refresh(enabled, monkeypatch):
    client, owner, account, emails, calls, revoked = enabled
    before = cache_state(owner, account, age=DAY + 2)

    def fail(token):
        raise DomainError(502, "Temporary upstream failure")

    monkeypatch.setattr(owner.provider, "contacts", fail)
    monkeypatch.setattr(
        owner.provider,
        "refresh",
        lambda token: {"access_token": "test", "refresh_token": "rotated-test"},
    )
    owner.sync.visit(account)
    assert owner.sync.process_one()
    after = cache_state(owner, account)
    assert owner.sync.cipher(account).decrypt(after["credential"]) == b"rotated-test"
    assert (after["fingerprints"], after["synced_at"]) == (
        before["fingerprints"],
        before["synced_at"],
    )
    with owner.database.connect() as c:
        owner.sync.attach(c)
        c.execute("UPDATE contacts_cache.imports SET retry_at=0")

    def stop_before_complete(token):
        owner.remove(account)
        return ["removed@example.invalid"], False

    monkeypatch.setattr(owner.provider, "contacts", stop_before_complete)
    owner.sync.visit(account)
    assert owner.sync.process_one() and cache_state(owner, account) is None
    assert client.get("/api/account/google").json()["imported"] is None


def test_inactivity_is_cleaned_without_a_visit_and_old_return_cannot_revive(enabled):
    client, owner, account, emails, calls, revoked = enabled
    cache_state(owner, account, age=DAY + 1, inactivity=INACTIVITY + 1)
    assert not client.get("/api/account/google").json()["sync_active"]
    client.get("/api/auth/session").raise_for_status()
    assert not owner.sync.process_one()
    owner.sync.sweep()
    assert cache_state(owner, account) is None
    assert calls == ["authorization_code"] and len(revoked) == 1


def test_revoked_access_stops_sync_and_cached_matches(enabled, monkeypatch):
    client, owner, account, emails, calls, revoked = enabled

    def invalid(credential):
        raise DomainError(401, "Reconnect")

    monkeypatch.setattr(owner.provider, "refresh", invalid)
    cache_state(owner, account, age=DAY + 1)
    owner.sync.visit(account)
    assert owner.sync.process_one()
    view = client.get("/api/account/google").json()
    assert not view["sync_active"] and view["imported"]["members"] == []


def test_live_upgrade_adopts_once_and_restoring_old_primary_does_not_resurrect_contacts(enabled):
    _, owner, account, _, _, _ = enabled
    marker = owner.sync.fingerprint(account, "legacy@example.invalid")

    def old_primary():
        with owner.database.connect() as c:
            c.execute(
                "UPDATE profile_imports SET payload=json_set(payload,"
                "'$.contacts_included',json('true'),'$.contact_fingerprints',json(?)) "
                "WHERE account_id=?",
                (json.dumps([marker]), account),
            )

    owner.remove(account, contacts_only=True)
    old_primary()
    owner.sync.initialize(adopt_legacy=True)
    owner.sync.initialize()
    row = cache_state(owner, account)
    assert json.loads(row["fingerprints"]) == [marker] and row["credential"] is None
    owner.remove(account, contacts_only=True)
    old_primary()
    owner.sync.initialize()
    assert cache_state(owner, account) is None
    assert owner.snapshot(account)["imported"] is None


def test_google_pagination_reaches_fifth_page_and_refuses_a_partial_snapshot(enabled, monkeypatch):
    _, owner, _, _, _, _ = enabled
    calls = []

    def contacts(url, *, token):
        n = int(parse_qs(urlsplit(url).query).get("pageToken", ["0"])[0])
        calls.append(n)
        result = {"connections": [{"emailAddresses": [{"value": f"person{n}@example.invalid"}]}]}
        if n < 4:
            result["nextPageToken"] = str(n + 1)
        return result

    monkeypatch.setattr(owner.provider, "request", contacts)
    addresses, partial = owner.provider.contacts("synthetic")
    assert len(addresses) == 5 and not partial and calls == list(range(5))
    monkeypatch.setattr("hivelane.adapters.google_people.CONTACT_PAGE_LIMIT", 2)
    with pytest.raises(DomainError, match="complete contact list"):
        owner.provider.contacts("synthetic")


def test_profile_only_import_preserves_contact_opt_in_and_credential(enabled):
    client, owner, account, _, _, revoked = enabled
    before = cache_state(owner, account)
    start = client.post("/api/account/google/start", json={"include_contacts": False}).json()
    query = parse_qs(urlsplit(start["authorization_url"]).query)
    assert CONTACTS_SCOPE not in query["scope"][0]
    client.post(
        "/api/account/google/complete", json={"state": query["state"][0], "code": "profile-preview"}
    ).raise_for_status()
    after = cache_state(owner, account)
    assert (after["fingerprints"], after["credential"], after["synced_at"]) == (
        before["fingerprints"],
        before["credential"],
        before["synced_at"],
    )
    view = client.get("/api/account/google").json()
    assert view["sync_active"] and view["google_discovery_email"] == "owner@gmail.com"
    assert revoked == []


def test_stopping_and_reenabling_sync_preserves_friends_and_replaces_suggestions(enabled):
    client, owner, account, emails, _, _ = enabled
    contacts = "/api/account/contacts"
    for name in ("first", "second"):
        client.app.state.store.create_account(name, "fixture-password", name)
        with owner.database.connect() as con:
            con.execute(
                "INSERT INTO account_profiles(account_id,display_name,email,contact_discoverable) "
                "SELECT id,?, ?,1 FROM accounts WHERE username=?",
                (name, name + "@example.invalid", name),
            )

    def suggestions():
        snapshot = client.get("/api/account/google?include_connected=false&preview=true").json()
        return [m["username"] for m in snapshot["imported"]["members"]]

    assert suggestions() == ["first"]
    client.post(contacts, json={"target": "first"}).raise_for_status()
    invite = client.get(contacts).json()["sent"][0]["id"]
    token = client.app.state.auth.login("first", "fixture-password")["access_token"]
    principal = client.app.state.auth.authenticate(token)
    changed = client.app.state.auth.change_password(
        principal, "fixture-password", "new-test-password"
    )
    headers = {"Authorization": "Bearer " + changed["access_token"]}
    client.post(f"{contacts}/{invite}/accept", headers=headers).raise_for_status()
    emails[:] = ["second@example.invalid"]
    cache_state(owner, account, age=DAY + 1)
    client.get("/api/auth/session").raise_for_status()
    assert owner.sync.process_one()
    assert suggestions() == ["second"]
    client.delete("/api/account/google/contacts").raise_for_status()
    assert suggestions() == []
    assert [m["username"] for m in client.get(contacts).json()["contacts"]] == ["first"]
    start = client.post("/api/account/google/start", json={"include_contacts": True}).json()
    state = parse_qs(urlsplit(start["authorization_url"]).query)["state"][0]
    client.post(
        "/api/account/google/complete", json={"state": state, "code": "reauthorized"}
    ).raise_for_status()
    assert suggestions() == ["second"]


def test_pause_keeps_matches_blocks_visits_and_invalidates_inflight_refresh(enabled, monkeypatch):
    client, owner, account, emails, calls, revoked = enabled
    path = "/api/account/google/contacts/sync"

    def act(action):
        return client.post(path, json={"action": action})

    before = cache_state(owner, account)
    assert act("refresh").status_code == 204
    assert act("refresh").status_code == 204
    original = owner.provider.contacts

    def paused(token):
        assert act("pause").status_code == 204
        return original(token)

    emails[:] = ["new@example.invalid"]
    monkeypatch.setattr(owner.provider, "contacts", paused)
    assert owner.sync.process_one()
    after = cache_state(owner, account, age=DAY + 60)
    assert after["fingerprints"] == before["fingerprints"]
    assert after["credential"] and not after["claim"] and not revoked
    assert act("refresh").status_code == 409
    owner.sync.visit(account)
    assert not owner.sync.process_one()
    info = client.get("/api/account/google").json()
    assert not info["sync_active"] and info["sync_paused"] and info["imported"]["contacts_included"]
    monkeypatch.setattr(owner.provider, "contacts", original)
    assert act("resume").status_code == 204
    assert owner.sync.process_one() and not owner.sync.process_one()
    assert cache_state(owner, account)["fingerprints"] != before["fingerprints"]
    client.delete("/api/account/google/contacts").raise_for_status()
    assert act("resume").status_code == 409
    assert not owner.sync.process_one()
    assert revoked == ["synthetic-refresh-credential"]


def test_cannot_reactivate_expired_contacts(enabled):
    client, owner, account, *_ = enabled
    cache_state(owner, account, inactivity=91 * DAY)
    for action in ["resume", "refresh"]:
        assert (
            client.post("/api/account/google/contacts/sync", json={"action": action}).status_code
            == 409
        )
    assert not owner.sync.process_one()
