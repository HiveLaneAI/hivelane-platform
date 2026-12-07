from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from hivelane.adapters import google_people
from hivelane.config import Settings
from hivelane.main import create_app
from hivelane.modules.identity.email_access import create_member

ORIGIN = "https://hivelane.test"
BROWSER = {"X-Hivelane-Client": "browser"}


def test_signin_is_browser_bound_and_existing_accounts_require_explicit_link(tmp_path, monkeypatch):
    app = create_app(
        Settings(
            data_dir=tmp_path,
            google_profile_origin=ORIGIN,
            google_signin_enabled=True,
            google_profile_client_id="demo-client",
            google_profile_client_secret="demo-secret",
        )
    )
    provider = app.state.google_import.provider
    nonce, address, subject = "", "new-member@gmail.com", "google-subject-new"

    def verify(token, request, audience):
        assert token == "signed-google-token" and audience == "demo-client"
        return {
            "sub": subject,
            "name": "Sample member",
            "picture": "https://lh3.googleusercontent.com/a/sample",
            "email": address,
            "email_verified": True,
            "nonce": nonce,
        }

    monkeypatch.setattr(google_people, "verify_oauth2_token", verify)
    monkeypatch.setattr(
        provider, "exchange", lambda code, verifier: {"id_token": "signed-google-token"}
    )

    with TestClient(app, base_url=ORIGIN, headers=BROWSER) as client:
        assert client.get("/api/auth/google").json() == {"enabled": True}

        def start(path="start"):
            nonlocal nonce
            response = client.post("/api/auth/google/" + path)
            assert response.status_code == 200, response.text
            url = urlsplit(response.json()["authorization_url"])
            query = parse_qs(url.query)
            assert url.hostname == "accounts.google.com"
            assert query["redirect_uri"] == [ORIGIN + "/account/google/callback"]
            assert query["code_challenge_method"] == ["S256"]
            assert set(query["scope"][0].split()) == {
                "openid",
                google_people.EMAIL_SCOPE,
                google_people.PROFILE_SCOPE,
            }
            nonce = query["nonce"][0]
            return {"state": query["state"][0], "code": "synthetic-code"}

        complete = "/api/auth/google/complete"
        request = start()
        with TestClient(app, base_url=ORIGIN, headers=BROWSER) as other:
            assert other.post(complete, json=request).status_code == 403
        proper_nonce = nonce
        nonce = "wrong"
        assert client.post(complete, json=request).status_code == 401
        nonce = proper_nonce
        assert client.post(complete, json=request).status_code == 400
        assert client.post(complete, json=start()).json() == {
            "authenticated": True,
            "registered": True,
        }
        account = client.get("/api/me").json()
        assert account["username"].startswith("sample_member_")
        assert client.get("/api/account/profile").json()["display_name"] == "Sample member"
        assert client.get("/api/account/profile").json()["photo_url"].endswith("/a/sample")
        assert (
            client.put(
                "/api/account/profile",
                json={"display_name": "Chosen name", "bio": "", "photo_action": "remove"},
            ).status_code
            == 200
        )
        assert not client.get("/api/account/google").json()["discoverable"]
        assert client.get("/api/agents").json()["agents"] == []
        assert client.delete("/api/auth/session").status_code == 204
        address = "changed-google-address@gmail.com"
        assert client.post(complete, json=start()).json() == {"authenticated": True}
        assert client.get("/api/me").json()["account_id"] == account["account_id"]
        saved = client.get("/api/account/profile").json()
        assert saved["display_name"] == "Chosen name" and not saved["photo_url"]
        assert client.delete("/api/auth/session").status_code == 204

        address, subject = "legacy-member@gmail.com", "google-subject-legacy"
        with app.state.community.database.connect() as connection:
            legacy = create_member(connection, "legacy_member", "Existing member", address)
        assert client.post(complete, json=start()).status_code == 409
        assert client.get("/api/auth/session").json() == {"authenticated": False}
        original = "initial-password-synthetic"
        app.state.store.create_account("pilot_member", original, "Pilot member")
        assert (
            client.post(
                "/api/auth/login", json={"username": "pilot_member", "password": original}
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/auth/password",
                json={
                    "current_password": original,
                    "new_password": "changed-password-synthetic",
                },
            ).status_code
            == 200
        )
        pilot = client.get("/api/me").json()["account_id"]
        assert pilot != legacy
        assert client.post(complete, json=start("link")).status_code == 409
        address = "pilot-link@gmail.com"
        assert client.post(complete, json=start("link")).json() == {"linked": True}
        assert client.get("/api/auth/google/link").json() == {"enabled": True, "linked": True}
        assert client.delete("/api/auth/session").status_code == 204
        assert client.post(complete, json=start()).status_code == 200
        assert client.get("/api/me").json()["account_id"] == pilot


@pytest.mark.parametrize(
    ("case", "status"),
    [
        ("discovery", 200),
        ("placeholder", 200),
        ("primary", 200),
        ("ambiguous", 409),
        ("admin", 409),
        ("password_change", 409),
        ("workspace", 409),
    ],
)
def test_previous_google_import_signs_into_only_the_matching_member(
    tmp_path, monkeypatch, case, status
):
    app = create_app(
        Settings(
            data_dir=tmp_path,
            google_profile_origin=ORIGIN,
            google_signin_enabled=True,
            google_profile_client_id="demo-client",
            google_profile_client_secret="demo-secret",
            admin_users=("previous_member",) if case == "admin" else (),
        )
    )
    imported = app.state.google_import
    email = "existing@gmail.com" if case != "workspace" else "existing@example.invalid"
    subject = "previous-google-subject"
    import_email = email if email.endswith("@gmail.com") else None
    monkeypatch.setattr(
        imported.provider,
        "fetch",
        lambda code, verifier, include_contacts: {
            "display_name": "Google profile",
            "bio": "",
            "contacts_included": include_contacts,
            "contact_emails": [],
            "verified_gmail": import_email,
            "has_more_contacts": False,
        },
    )
    monkeypatch.setattr(imported.provider, "exchange", lambda code, verifier: {})
    monkeypatch.setattr(
        imported.provider,
        "verified_identity",
        lambda grant, nonce: (subject, email, True, "Google profile", None),
    )
    with TestClient(app, base_url=ORIGIN, headers=BROWSER) as client:
        with imported.database.connect() as connection:
            member = create_member(
                connection,
                "previous_member",
                "previous_member" if case == "placeholder" else "Existing profile",
                email if case in ("primary", "workspace") else None,
            )
        import_url = imported.start(member, True)["authorization_url"]
        imported.complete(
            member, parse_qs(urlsplit(import_url).query)["state"][0], "fixture-import"
        )
        with imported.database.connect() as connection:
            if case == "ambiguous":
                create_member(connection, "other_member", "Conflicting profile", email)
            if case == "password_change":
                connection.execute(
                    "UPDATE accounts SET must_change_password=1 WHERE id=?", (member,)
                )
            member_count = connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]

        def signin():
            start = client.post("/api/auth/google/start")
            state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
            return client.post(
                "/api/auth/google/complete", json={"state": state, "code": "fixture"}
            )

        assert signin().status_code == status
        with imported.database.connect() as connection:
            assert connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == member_count
        if status == 200:
            assert client.get("/api/me").json()["account_id"] == member
            assert client.get("/api/account/profile").json()["display_name"] == (
                "Google profile" if case == "placeholder" else "Existing profile"
            )
            assert client.get("/api/auth/google/link").json()["linked"] is True
            assert client.delete("/api/auth/session").status_code == 204
            subject = "unrelated-google-subject"
            assert signin().status_code == 409
        assert client.get("/api/auth/session").json()["authenticated"] is False


@pytest.mark.parametrize(
    ("requested", "granted", "failed_read", "expected"),
    [
        (True, True, False, "imported"),
        (True, False, False, "skipped"),
        (True, True, True, "incomplete"),
        (False, True, False, None),
    ],
)
def test_contacts_at_signin_use_one_grant_and_keep_identity_independent(
    tmp_path, monkeypatch, requested, granted, failed_read, expected
):
    from hivelane.errors import DomainError

    app = create_app(
        Settings(
            data_dir=tmp_path,
            google_profile_origin=ORIGIN,
            google_signin_enabled=True,
            google_profile_client_id="sample-client",
            google_profile_client_secret="sample-secret",
        )
    )
    imported = app.state.google_import
    exchanges = []
    reads = []
    scopes = [google_people.PROFILE_SCOPE, "email", "openid"]
    if granted:
        scopes.append(google_people.CONTACTS_SCOPE)

    def exchange(code, verifier):
        exchanges.append(code)
        return {"access_token": "sample-token", "scope": " ".join(scopes)}

    def google(url, *, token):
        assert token == "sample-token"
        reads.append(url)
        if failed_read:
            raise DomainError(502, "People API unavailable")
        if url == google_people.USERINFO:
            return {"email": "reader@gmail.com", "email_verified": True}
        if "/connections?" in url:
            return {
                "connections": [
                    {
                        "emailAddresses": [
                            {"value": "known@example.invalid"},
                            {"value": "private@example.invalid"},
                        ]
                    }
                ]
            }
        return {
            "names": [{"displayName": "Reader"}],
            "photos": [{"url": "https://lh3.googleusercontent.com/a/reader"}],
        }

    monkeypatch.setattr(imported.provider, "exchange", exchange)
    monkeypatch.setattr(imported.provider, "request", google)
    monkeypatch.setattr(
        imported.provider,
        "verified_identity",
        lambda grant, nonce: ("reader-sub", "reader@gmail.com", True, "Reader", None),
    )
    with TestClient(app, base_url=ORIGIN, headers=BROWSER) as client:
        with imported.database.connect() as connection:
            friend = create_member(connection, "contact", "Known contact", "known@example.invalid")
            create_member(connection, "private_member", "Private member", "private@example.invalid")
        imported.set_discoverable(friend, True)
        start = client.post("/api/auth/google/start", params={"include_contacts": requested})
        params = parse_qs(urlsplit(start.json()["authorization_url"]).query)
        assert (google_people.CONTACTS_SCOPE in params["scope"][0].split()) is requested
        response = client.post(
            "/api/auth/google/complete", json={"state": params["state"][0], "code": "one-code"}
        )
        assert response.json() == {
            "authenticated": True,
            "registered": True,
            **({"contacts": expected} if expected else {}),
        }
        assert client.get("/api/auth/session").json()["authenticated"]
        assert exchanges == ["one-code"]
        assert bool(reads) is (requested and granted)
        view = "/api/account/google?include_connected=false"
        snapshot = client.get(view).json()["imported"]
        assert not client.get("/api/account/contacts").json()["sent"]
        if expected == "imported":
            assert (
                client.get("/api/account/profile").json()["photo_url"]
                == "https://lh3.googleusercontent.com/a/reader"
            )
            assert snapshot["members"] == [{"display_name": "Known contact", "username": "contact"}]
            assert (
                client.post("/api/account/contacts", json={"target": "@contact"}).status_code == 204
            )
            assert client.get(view).json()["imported"]["members"] == []
            assert len(client.get("/api/account/contacts").json()["sent"]) == 1
        else:
            assert snapshot is None
