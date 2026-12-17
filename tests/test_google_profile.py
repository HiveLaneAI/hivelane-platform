import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from hivelane.adapters.google_people import (
    CONTACTS_SCOPE,
    EMAIL_SCOPE,
    PEOPLE,
    PROFILE_SCOPE,
    TOKEN,
    USERINFO,
    GooglePeople,
)
from hivelane.config import Settings
from hivelane.main import create_app

ORIGIN = "https://hivelane.test"
BROWSER = {"X-Hivelane-Client": "browser"}


def test_google_import_finds_only_discoverable_members_with_verified_email(tmp_path, web_dir):
    app = create_app(
        Settings(
            web_dir=web_dir,
            data_dir=tmp_path,
            google_profile_origin=ORIGIN,
            google_profile_client_id="synthetic-client",
            google_profile_client_secret="synthetic-client-secret",
        )
    )
    provider = app.state.google_import.provider
    calls = []
    granted_scope = PROFILE_SCOPE
    challenge = ""

    def google_api(url, *, token=None, data=None):
        parts = urlsplit(url)
        fields = parse_qs(parts.query)
        calls.append(parts.path)
        if url == TOKEN:
            assert data["client_secret"] == "synthetic-client-secret"
            assert data["redirect_uri"] == ORIGIN + "/account/google/callback"
            digest = hashlib.sha256(data["code_verifier"].encode()).digest()
            assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == challenge
            return {"access_token": "synthetic-token", "scope": granted_scope}
        assert token == "synthetic-token"
        if url.startswith(PEOPLE + "?"):
            assert fields == {"personFields": ["names,biographies,photos"]}
            return {
                "names": [
                    {"displayName": "Alternative"},
                    {
                        "displayName": "Google Profile",
                        "metadata": {"primary": True},
                    },
                ],
                "biographies": [{"value": "Imported introduction"}],
                "photos": [{"url": "https://lh3.googleusercontent.com/a/test"}],
                "phoneNumbers": ["Excluded"],
            }
        assert url.startswith(PEOPLE + "/connections?")
        assert fields["personFields"] == ["emailAddresses"]
        assert fields["sources"] == ["READ_SOURCE_TYPE_CONTACT"]
        if not fields.get("pageToken"):
            return {
                "connections": [
                    {
                        "emailAddresses": [
                            {
                                "value": "unregistered@example.invalid",
                                "metadata": {"primary": True},
                            },
                            {"value": " BOB@example.invalid "},
                            {"value": "alice@example.invalid"},
                            {"value": "not an email"},
                        ],
                    }
                ],
                "nextPageToken": "second",
            }
        assert fields["pageToken"] == ["second"]
        return {
            "connections": [
                {"emailAddresses": [{"value": "bob@example.invalid"}]},
                {"emailAddresses": [{"value": "charlie@example.invalid"}]},
                {"emailAddresses": [{"value": "later@example.invalid"}]},
            ],
        }

    provider.request = google_api

    def account(username, *, verified=False):
        auth = app.state.auth
        original = "synthetic-initial-password"
        app.state.store.create_account(username, original, username.title())
        login = auth.login(username, original)
        principal = auth.authenticate(login["access_token"])
        if verified:
            with app.state.google_import.database.connect() as connection:
                connection.execute(
                    "INSERT INTO account_profiles(account_id,email,display_name) VALUES (?,?,?)",
                    (principal.account_id, f"{username}@example.invalid", username.title()),
                )
        updated = auth.change_password(principal, original, "synthetic-updated-password")
        return {"Authorization": "Bearer " + updated["access_token"], **BROWSER}

    with TestClient(app, base_url=ORIGIN) as client:
        alice = account("alice", verified=True)
        bob = account("bob", verified=True)
        charlie = account("charlie")
        discoverability = "/api/account/contacts/discoverability"
        assert (
            client.put(discoverability, headers=charlie, json={"discoverable": True}).status_code
            == 409
        )
        assert (
            client.put(discoverability, headers=alice, json={"discoverable": True}).status_code
            == 204
        )

        def start(include_contacts):
            response = client.post(
                "/api/account/google/start",
                headers=alice,
                json={"include_contacts": include_contacts},
            )
            assert response.status_code == 200, response.text
            parts = urlsplit(response.json()["authorization_url"])
            assert parts.hostname == "accounts.google.com"
            args = parse_qs(parts.query)
            assert args["access_type"] == ["offline" if include_contacts else "online"]
            assert args["code_challenge_method"] == ["S256"]
            assert args["redirect_uri"] == [ORIGIN + "/account/google/callback"]
            return args

        assert client.get("/account/google/callback").status_code == 200
        args = start(False)
        challenge = args["code_challenge"][0]
        assert args["scope"] == [PROFILE_SCOPE]
        callback = {"state": args["state"][0], "code": "synthetic-code"}
        assert (
            client.post("/api/account/google/complete", headers=bob, json=callback).status_code
            == 400
        )
        assert not calls
        assert (
            client.post("/api/account/google/complete", headers=alice, json=callback).status_code
            == 204
        )
        assert (
            client.post("/api/account/google/complete", headers=alice, json=callback).status_code
            == 400
        )
        assert calls == ["/token", "/v1/people/me"]
        info = client.get("/api/account/google", headers=alice).json()["imported"]
        assert info["display_name"] == "Google Profile"
        assert info["bio"] == "Imported introduction"
        assert info["photo_url"] == "https://lh3.googleusercontent.com/a/test"
        assert not client.get("/api/account/profile", headers=alice).json()["photo_url"]
        assert info["members"] == []
        assert client.get("/api/account/profile", headers=alice).json()["display_name"] == "Alice"

        def complete_contacts():
            nonlocal challenge
            args = start(True)
            challenge = args["code_challenge"][0]
            assert set(args["scope"][0].split()) == {
                PROFILE_SCOPE,
                CONTACTS_SCOPE,
                "openid",
                EMAIL_SCOPE,
            }
            return client.post(
                "/api/account/google/complete",
                headers=alice,
                json={"state": args["state"][0], "code": "synthetic-contact-code"},
            )

        assert complete_contacts().status_code == 403
        assert client.get("/api/account/google", headers=alice).json()["imported"] == info
        granted_scope += " " + CONTACTS_SCOPE
        assert complete_contacts().status_code == 204

        def matches():
            reply = client.get("/api/account/google", headers=alice)
            assert "@example.invalid" not in reply.text
            assert "synthetic-token" not in reply.text
            return reply.json()["imported"]["members"]

        assert matches() == []
        assert (
            client.put(discoverability, headers=bob, json={"discoverable": True}).status_code == 204
        )
        assert matches() == [{"username": "bob", "display_name": "Bob"}]
        profile = "/api/account/network/members/bob"
        preview = "/api/account/google?include_connected=false&preview=true"
        source = {"provider": "google", "label": "Google Contacts", "email": "bob@example.invalid"}
        member = client.get(profile, headers=alice).json()
        assert member["username"] == "bob" and member["sources"] == [source]
        assert client.get(preview, headers=alice).json()["imported"]["members"] == [
            {"username": "bob", "display_name": "Bob", "bio": "", "sources": [source]}
        ]
        assert (
            client.put(
                "/api/account/profile",
                headers=bob,
                json={"display_name": "Bob", "bio": "Researcher"},
            ).status_code
            == 200
        )
        # Discovery via Google Contacts does not grant access to a friends-only bio.
        assert client.get(preview, headers=alice).json()["imported"]["members"][0]["bio"] == ""
        assert client.get(profile, headers=alice).json()["bio"] == ""
        assert client.post(
            "/api/auth/login",
            headers=BROWSER,
            json={"username": "bob", "password": "synthetic-updated-password"},
        ).is_success
        assert client.put(
            "/api/account/privacy", headers=BROWSER, json={"profile_audience": "members"}
        ).is_success
        assert (
            client.get(preview, headers=alice).json()["imported"]["members"][0]["bio"]
            == "Researcher"
        )
        assert client.get(profile, headers=alice).json()["bio"] == "Researcher"
        assert client.put(
            "/api/account/privacy", headers=BROWSER, json={"profile_audience": "friends"}
        ).is_success
        assert client.delete("/api/auth/session", headers=BROWSER).is_success
        assert client.get("/api/account/network/members/alice", headers=bob).status_code == 404
        assert (
            client.put(
                "/api/account/profile",
                headers=alice,
                json={
                    "display_name": "My profile",
                    "bio": "Edited intro",
                    "photo_action": "use_google",
                },
            ).json()["photo_url"]
            == info["photo_url"]
        )
        later = account("later", verified=True)
        assert (
            client.put(discoverability, headers=later, json={"discoverable": True}).status_code
            == 204
        )
        assert matches() == [
            {"username": "bob", "display_name": "Bob"},
            {"username": "later", "display_name": "Later"},
        ]
        assert (
            client.put(discoverability, headers=bob, json={"discoverable": False}).status_code
            == 204
        )
        assert matches() == [{"username": "later", "display_name": "Later"}]
        assert "bob@example.invalid" not in client.get(preview, headers=alice).text
        assert client.get(profile, headers=alice).status_code == 404
        with app.state.google_import.database.connect() as connection:
            stored = connection.execute("SELECT payload FROM profile_imports").fetchone()[0]
        assert "@example.invalid" not in stored
        assert "synthetic-token" not in stored
        assert "contact_fingerprints" not in stored
        assert client.get("/api/account/google", headers=bob).json()["imported"] is None
        assert client.get("/api/account/contacts", headers=alice).json() == {
            "contacts": [],
            "received": [],
            "sent": [],
        }
        assert client.get("/api/v1/sources", headers=alice).json()["connections"] == []
        pending = start(True)
        assert client.delete("/api/account/google", headers=alice).status_code == 204
        assert client.get("/api/account/google", headers=alice).json()["imported"] is None
        assert (
            client.post(
                "/api/account/google/complete",
                headers=alice,
                json={"state": pending["state"][0], "code": "synthetic-canceled-code"},
            ).status_code
            == 400
        )


def test_google_import_requires_configuration_and_owner(pilot):
    client, people, _ = pilot
    alice = people["alice"]
    assert client.get("/api/account/google").status_code == 401
    assert client.get("/api/account/google", headers=alice["agent"]).status_code == 403
    response = client.get("/api/account/google", headers=alice["owner"])
    assert response.json() == {
        "enabled": False,
        "sync_active": False,
        "sync_paused": False,
        "sync_pending": False,
        "imported": None,
        "has_verified_email": False,
        "google_discovery_email": None,
        "discoverable": False,
    }
    assert (
        client.post(
            "/api/account/google/start",
            headers={**BROWSER, **alice["owner"]},
            json={},
        ).status_code
        == 503
    )


def test_google_verified_gmail_enables_mutual_discovery_for_existing_accounts(pilot):
    client, people, database = pilot
    provider = GooglePeople(
        Settings(
            data_dir=database.path.parent,
            google_profile_origin=ORIGIN,
            google_profile_client_id="synthetic-client",
            google_profile_client_secret="synthetic-client-secret",
        )
    )
    client.app.state.google_import.sync.provider = provider
    client.app.state.google_import.provider = provider
    stamps = {
        "alice": ("ALICE@gmail.com", True, "bob@gmail.com"),
        "bob": ("bob@gmail.com", True, "alice@gmail.com"),
        "unverified": ("charlie@gmail.com", False, "alice@gmail.com"),
        "outside": ("charlie@example.invalid", True, "alice@gmail.com"),
        "replacement": ("new-bob@gmail.com", True, "alice@gmail.com"),
    }

    def google_api(url, *, token=None, data=None):
        if url == TOKEN:
            return {"access_token": data["code"], "scope": f"profile {CONTACTS_SCOPE} email openid"}
        email, verified, contact = stamps[token]
        if url == USERINFO:
            return {"email": email, "email_verified": verified}
        if url.startswith(PEOPLE + "/connections?"):
            return {"connections": [{"emailAddresses": [{"value": contact}]}]}
        assert url.startswith(PEOPLE + "?")
        return {
            "names": [{"displayName": "Google Profile Name"}],
            "photos": [{"url": "https://lh3.googleusercontent.com/a/synthetic-bob"}],
        }

    provider.request = google_api
    endpoint = "/api/account/google"

    def import_contacts(member, code):
        headers = {**people[member]["owner"], **BROWSER}
        start = client.post(endpoint + "/start", headers=headers, json={"include_contacts": True})
        state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
        return client.post(
            endpoint + "/complete", headers=headers, json={"state": state, "code": code}
        )

    def settings(member):
        return client.get(endpoint, headers=people[member]["owner"]).json()

    def enable(member):
        return client.put(
            "/api/account/contacts/discoverability",
            headers=people[member]["owner"],
            json={"discoverable": True},
        )

    def matches(member):
        return [row["username"] for row in settings(member)["imported"]["members"]]

    for code in ("unverified", "outside"):
        assert import_contacts("charlie", code).status_code == 204
        assert not settings("charlie")["has_verified_email"]
        assert enable("charlie").status_code == 409
    for member in ("alice", "bob"):
        assert import_contacts(member, member).status_code == 204
        assert settings(member)["google_discovery_email"] == member + "@gmail.com"
        assert not settings(member)["discoverable"]
    assert import_contacts("charlie", "alice").status_code == 409
    assert settings("charlie")["google_discovery_email"] is None
    assert matches("alice") == matches("bob") == []
    assert enable("alice").status_code == enable("bob").status_code == 204
    assert matches("alice") == ["bob"]
    assert matches("bob") == ["alice"]
    alice, bob = people["alice"]["owner"], people["bob"]["owner"]
    contacts = "/api/account/contacts"
    assert client.post(contacts, headers=alice, json={"target": "@bob"}).status_code == 204
    received = client.get(contacts, headers=bob).json()["received"][0]
    assert client.post(f"{contacts}/{received['id']}/accept", headers=bob).status_code == 204
    profile = "/api/account/network/members/bob"
    assert client.get(profile, headers=alice).json()["sources"][0]["email"] == "bob@gmail.com"
    charlie = people["charlie"]["owner"]
    assert (
        client.get(endpoint + "?include_connected=false", headers=alice).json()["imported"][
            "members"
        ]
        == []
    )
    client.post(contacts, headers=charlie, json={"target": "alice"}).raise_for_status()
    incoming = client.get(contacts, headers=alice).json()["received"][0]["id"]
    client.post(f"{contacts}/{incoming}/accept", headers=alice).raise_for_status()
    for headers in (alice, bob):
        client.put(
            "/api/account/network/visibility", headers=headers, json={"visible": True}
        ).raise_for_status()
    for action, expected in [
        ("use_google", "https://lh3.googleusercontent.com/a/synthetic-bob"),
        ("remove", None),
    ]:
        result = client.put(
            "/api/account/profile",
            headers=bob,
            json={"display_name": "River", "bio": "Advisor", "photo_action": action},
        )
        result.raise_for_status()
        friend = next(
            r
            for r in client.get(contacts, headers=alice).json()["contacts"]
            if r["username"] == "bob"
        )
        secondary = next(
            r
            for r in client.get("/api/account/network", headers=charlie).json()["suggestions"]
            if r["username"] == "bob"
        )
        for row in (
            friend,
            secondary,
            client.get(profile, headers=charlie).json(),
            client.get(profile, headers=alice).json(),
        ):
            assert row["display_name"] == "River" and row.get("photo_url") == expected
        indirect = client.get(profile, headers=charlie)
        assert indirect.json()["sources"] == [] and "bob@gmail.com" not in indirect.text
    with database.connect() as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM account_profiles WHERE email IS NOT NULL"
            ).fetchone()[0]
            == 0
        )
    assert import_contacts("bob", "bob").status_code == 204
    assert settings("bob")["discoverable"]
    assert import_contacts("bob", "replacement").status_code == 204
    assert not settings("bob")["discoverable"]
    friend = client.get(profile, headers=alice)
    assert friend.status_code == 200 and friend.json()["sources"] == []
    assert "gmail.com" not in friend.text
    assert matches("alice") == []
    assert client.delete(endpoint, headers=people["alice"]["owner"]).status_code == 204
    assert settings("alice")["google_discovery_email"] is None
    assert matches("bob") == []
