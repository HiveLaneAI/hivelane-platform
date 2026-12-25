from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from hivelane.adapters import google_people
from hivelane.config import Settings
from hivelane.infrastructure.migrations import v021_owner_settings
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
            if path == "link":
                assert client.post("/api/auth/google/link").status_code == 403
                response = client.post(
                    "/api/auth/google/link", json={"current_password": "changed-password-synthetic"}
                )
            else:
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
        # Replayed callbacks, password rotation and linking do not start sessions.
        with app.state.auth.database.connect() as c:
            assert [
                tuple(r)
                for r in c.execute("SELECT account_id,kind,method FROM login_event ORDER BY rowid")
            ] == [
                (account["account_id"], "registration_session", "google"),
                (account["account_id"], "login", "google"),
                (pilot, "login", "password"),
                (pilot, "login", "google"),
            ]


@pytest.mark.parametrize(
    ("case", "status"),
    [
        ("discovery", 200),
        ("new_import", 409),
        ("replacement", 409),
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
            if case != "new_import":
                # Reproduce a database that already had this import at upgrade.
                connection.execute("DROP TABLE browser_sessions")
                connection.execute("DROP TABLE account_preferences")
                for sql in v021_owner_settings.STATEMENTS:
                    connection.execute(sql)
            member_count = connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        if case == "replacement":
            email = import_email = "other@gmail.com"
            new_url = imported.start(member, True)["authorization_url"]
            imported.complete(member, parse_qs(urlsplit(new_url).query)["state"][0], "later-import")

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
            assert not client.get("/api/account/settings").json()["has_password"]
            assert client.post("/api/account/google/unlink", json={}).status_code == 409
            if case == "discovery":
                # Explicit unlink must not be undone by the import-based upgrade.
                password = "synthetic-member-password"
                assert client.post(
                    "/api/account/password", json={"new_password": password}
                ).is_success
                assert client.post(
                    "/api/account/google/unlink", json={"current_password": password}
                ).is_success
                assert not client.get("/api/auth/google/link").json()["linked"]
                assert client.get("/api/account/google").json()["imported"] is not None
            assert client.delete("/api/auth/session").status_code == 204
            if case == "discovery":
                assert signin().status_code == 409
            subject = "unrelated-google-subject"
            assert signin().status_code == 409
        assert client.get("/api/auth/session").json()["authenticated"] is False


@pytest.mark.parametrize("params", [{}, {"include_contacts": "true"}])
def test_google_signin_only_identifies_even_with_a_broader_grant(tmp_path, monkeypatch, params):
    app = create_app(
        Settings(
            data_dir=tmp_path,
            google_profile_origin=ORIGIN,
            google_signin_enabled=True,
            google_profile_client_id="sample-client",
            google_profile_client_secret="sample-secret",
        )
    )
    provider = app.state.google_signin.provider
    monkeypatch.setattr(
        provider,
        "exchange",
        lambda *_: {
            "scope": f"openid email profile {google_people.CONTACTS_SCOPE}",
            "refresh_token": "unused-test-token",
        },
    )
    monkeypatch.setattr(
        provider,
        "verified_identity",
        lambda grant, nonce: ("reader-sub", "reader@gmail.com", True, "Reader", None),
    )
    monkeypatch.setattr(provider, "request", lambda *_a, **_kw: pytest.fail("Unexpected API read"))
    with TestClient(app, base_url=ORIGIN, headers=BROWSER) as client:
        for first_login in [True, False]:
            start = client.post("/api/auth/google/start", params=params)
            query = parse_qs(urlsplit(start.json()["authorization_url"]).query)
            assert set(query["scope"][0].split()) == {
                "openid",
                google_people.EMAIL_SCOPE,
                google_people.PROFILE_SCOPE,
            }
            assert query["access_type"] == ["online"]
            response = client.post(
                "/api/auth/google/complete", json={"state": query["state"][0], "code": "one-code"}
            )
            assert response.json() == {
                "authenticated": True,
                **({"registered": True} if first_login else {}),
            }
            assert client.get("/api/auth/session").json()["authenticated"]
            wallet = client.get("/api/v1/hosted/workspace").json()["wallet"]
            assert wallet["available"] == 100 and len(wallet["activity"]) == 1
            config = client.get("/api/account/google").json()
            assert config["sync_active"] is False and config["imported"] is None
            assert all(
                not source["enabled"]
                for source in client.get("/api/v1/connector-settings").json()["connectors"]
            )
            assert client.delete("/api/auth/session").status_code == 204


def test_google_link_is_aborted_if_browser_revoked_during_provider_exchange(tmp_path, monkeypatch):
    app = create_app(
        Settings(
            data_dir=tmp_path,
            google_profile_origin=ORIGIN,
            google_signin_enabled=True,
            google_profile_client_id="demo-client",
            google_profile_client_secret="demo-secret",
            password_signup_enabled=True,
        )
    )
    signin = app.state.google_signin
    with TestClient(app, base_url=ORIGIN, headers=BROWSER) as client:
        password = "current-member-password"
        assert client.post(
            "/api/auth/register/password", json={"username": "member", "password": password}
        ).is_success
        account = client.get("/api/me").json()["account_id"]
        token = client.cookies["hivelane_session"]
        url = client.post("/api/auth/google/link", json={"current_password": password}).json()[
            "authorization_url"
        ]
        state = parse_qs(urlsplit(url).query)["state"][0]

        def exchange(code, verifier):
            app.state.auth.logout(token)
            return {}

        monkeypatch.setattr(signin.provider, "exchange", exchange)
        monkeypatch.setattr(
            signin.provider,
            "verified_identity",
            lambda grant, nonce: ("subject", "new@gmail.com", True, "New", None),
        )
        assert (
            client.post(
                "/api/auth/google/complete", json={"state": state, "code": "fixture"}
            ).status_code
            == 403
        )
        assert not signin.is_linked(account)
