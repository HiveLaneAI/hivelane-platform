import hmac
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from hivelane.adapters.facebook_profile import FRIENDS_SCOPE, GRAPH, PROFILE_SCOPE
from hivelane.config import Settings
from hivelane.main import create_app

ORIGIN = "https://hivelane.test"
BROWSER = {"X-Hivelane-Client": "browser"}
TEST_SECRET = "synthetic-app-secret"
TEST_TOKEN = "synthetic-facebook-token"


def test_consent_imports_facebook_name_and_eligible_friends_privately(tmp_path, web_dir):
    app = create_app(
        Settings(
            web_dir=web_dir,
            data_dir=tmp_path,
            facebook_profile_origin=ORIGIN,
            facebook_app_id="synthetic-app",
            facebook_app_secret=TEST_SECRET,
        )
    )
    provider = app.state.facebook_import.provider
    calls = []
    friends_granted = False

    def graph_api(url, *, token=None):
        assert url.startswith(GRAPH + "/")
        parts = urlsplit(url)
        fields = parse_qs(parts.query)
        path = parts.path.removeprefix("/v27.0")
        calls.append(path)
        if path == "/oauth/access_token":
            assert token is None
            assert fields["client_secret"] == [TEST_SECRET]
            assert fields["redirect_uri"] == [ORIGIN + "/account/facebook/callback"]
            return {"access_token": TEST_TOKEN}
        assert token == TEST_TOKEN
        proof = hmac.new(TEST_SECRET.encode(), TEST_TOKEN.encode(), "sha256").hexdigest()
        assert fields.pop("appsecret_proof") == [proof]
        if path == "/me":
            assert fields == {"fields": ["name"]}
            return {"name": "Facebook Profile", "email": "unrequested@example.invalid"}
        if path == "/me/permissions":
            return {
                "data": [
                    {"permission": PROFILE_SCOPE, "status": "granted"},
                    {
                        "permission": FRIENDS_SCOPE,
                        "status": "granted" if friends_granted else "declined",
                    },
                ]
            }
        assert path == "/me/friends"
        assert fields["fields"] == ["name"]
        if not fields.get("after"):
            return {
                "data": [{"name": "Eligible Facebook friend", "id": "42"}],
                "paging": {
                    "next": "https://untrusted.example.invalid/path",
                    "cursors": {"after": "opaque-cursor"},
                },
            }
        assert fields["after"] == ["opaque-cursor"]
        return {"data": [{"name": "Another friend", "id": "43"}]}

    provider.request = graph_api

    def account(username):
        auth = app.state.auth
        original = "synthetic-initial-password"
        app.state.store.create_account(username, original, username.title())
        login = auth.login(username, original)
        principal = auth.authenticate(login["access_token"])
        updated = auth.change_password(principal, original, "synthetic-updated-password")
        return {"Authorization": "Bearer " + updated["access_token"], **BROWSER}

    with TestClient(app, base_url=ORIGIN) as client:
        alice, bob = account("alice"), account("bob")

        def start(include_friends):
            response = client.post(
                "/api/account/facebook/start",
                headers=alice,
                json={"include_friends": include_friends},
            )
            assert response.status_code == 200, response.text
            parts = urlsplit(response.json()["authorization_url"])
            assert parts.hostname == "www.facebook.com"
            args = parse_qs(parts.query)
            assert args["response_type"] == ["code"]
            assert args["redirect_uri"] == [ORIGIN + "/account/facebook/callback"]
            assert "client_secret" not in args
            return args

        def finish(args, actor=alice):
            return client.post(
                "/api/account/facebook/complete",
                headers=actor,
                json={"state": args["state"][0], "code": "synthetic-code"},
            )

        assert client.get("/account/facebook/callback").status_code == 200
        args = start(False)
        assert args["scope"] == [PROFILE_SCOPE]
        assert finish(args, bob).status_code == 400
        assert not calls
        assert finish(args).status_code == 204
        assert finish(args).status_code == 400
        assert calls == ["/oauth/access_token", "/me"]
        info = client.get("/api/account/facebook", headers=alice).json()["imported"]
        assert info["display_name"] == "Facebook Profile"
        assert info["friends"] == []
        assert client.get("/api/account/profile", headers=alice).json()["display_name"] == "alice"

        args = start(True)
        assert set(args["scope"][0].split(",")) == {PROFILE_SCOPE, FRIENDS_SCOPE}
        assert finish(args).status_code == 403
        assert client.get("/api/account/facebook", headers=alice).json()["imported"] == info
        friends_granted = True
        assert finish(start(True)).status_code == 204
        snapshot = client.get("/api/account/facebook", headers=alice)
        assert snapshot.json()["imported"]["friends"] == [
            "Eligible Facebook friend",
            "Another friend",
        ]
        assert TEST_TOKEN not in snapshot.text
        assert "unrequested@example.invalid" not in snapshot.text
        assert client.get("/api/account/facebook", headers=bob).json()["imported"] is None
        assert client.get("/api/account/contacts", headers=alice).json() == {
            "contacts": [],
            "received": [],
            "sent": [],
        }
        assert client.get("/api/v1/sources", headers=alice).json()["connections"] == []
        pending = start(True)
        assert client.delete("/api/account/facebook", headers=alice).status_code == 204
        assert client.get("/api/account/facebook", headers=alice).json()["imported"] is None
        assert finish(pending).status_code == 400


def test_facebook_import_requires_configuration_and_owner(pilot):
    client, people, _ = pilot
    alice = people["alice"]
    assert client.get("/api/account/facebook").status_code == 401
    assert client.get("/api/account/facebook", headers=alice["agent"]).status_code == 403
    response = client.get("/api/account/facebook", headers=alice["owner"])
    assert response.json() == {"enabled": False, "imported": None}
    assert (
        client.post(
            "/api/account/facebook/start",
            headers={**BROWSER, **alice["owner"]},
            json={},
        ).status_code
        == 503
    )
