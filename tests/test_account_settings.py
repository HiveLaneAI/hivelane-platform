"""Owner controls from a real browser session, including their effect on other members."""

import base64
from dataclasses import replace

from conftest import CHANGED_PASSWORD, start_job
from test_endpoints import KEY_A, KEY_B, URL_A, URL_B

BROWSER = {"X-Hivelane-Client": "browser"}
CONFIRM = {"current_password": CHANGED_PASSWORD}
SETTINGS = "/api/account/settings"
PRIVACY = "/api/account/privacy"
PROFILE = "/api/account/profile"
MEMBER = "/api/account/network/members/alice"


def sign_in(client, username="alice"):
    client.base_url = "https://testserver"
    client.headers.update(BROWSER)
    client.cookies.clear()
    response = client.post(
        "/api/auth/login", json={"username": username, "password": CHANGED_PASSWORD}
    )
    assert response.is_success, response.text
    return client.cookies["hivelane_session"]


def test_browser_owner_only_and_session_revocation(pilot):
    client, people, _ = pilot
    for kind in ("owner", "agent"):
        assert client.get(SETTINGS, headers=people["alice"][kind]).status_code == 403
    old = sign_in(client)
    first = client.get(SETTINGS).json()
    assert first["has_password"] and first["username"] == "alice"
    assert client.get(SETTINGS, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert (
        client.put(
            PRIVACY, json={"network_visible": True}, headers={"X-Hivelane-Client": ""}
        ).status_code
        == 401
    )
    sign_in(client, "bob")
    endpoint = "/api/account/sessions/revoke"
    selection = {"id": first["sessions"][0]["id"]}
    assert client.post(endpoint, json=selection).status_code == 404
    second = sign_in(client)
    sessions = client.get(SETTINGS).json()["sessions"]
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    assert old not in str(sessions) and second not in str(sessions)
    assert client.post(endpoint, json=selection).status_code == 204
    assert len(client.get(SETTINGS).json()["sessions"]) == 1
    assert client.get("/api/me", headers={"Authorization": "Bearer " + old}).status_code == 401


def test_profile_privacy_is_enforced_in_member_and_network_reads(pilot):
    client, people, db = pilot
    sign_in(client)
    bob, charlie = people["bob"]["owner"], people["charlie"]["owner"]
    for username in ("bob", "charlie"):
        assert client.post("/api/account/contacts", json={"target": username}).is_success
        headers = people[username]["owner"]
        pending = client.get("/api/account/contacts", headers=headers).json()["received"][0]
        assert client.post(
            f"/api/account/contacts/{pending['id']}/accept", headers=headers
        ).is_success
    profile = {"display_name": "Author", "bio": "a" * 320, "tone": "iris"}
    assert (
        client.put(PROFILE, json=profile | {"avatar": "data:image/svg+xml,<svg/>"}).status_code
        == 422
    )
    assert client.put(PROFILE, json=profile).json()["tone"] == "iris"
    assert client.put(PROFILE, json={"display_name": "Person"}).json()["bio"] == profile["bio"]
    with db.connect() as c:
        assert (
            c.execute(
                "SELECT name FROM agents WHERE id=?", (people["alice"]["agent_id"],)
            ).fetchone()[0]
            != "Person"
        )
    assert client.put(
        PRIVACY,
        json={
            "profile_audience": "private",
            "friends_audience": "private",
            "network_visible": True,
        },
    ).is_success
    brief = client.get(MEMBER, headers=bob).json()
    assert not brief["bio"] and not brief["photo_url"]
    assert client.get(MEMBER + "/friends", headers=bob).status_code == 404
    assert client.put(
        PRIVACY, json={"profile_audience": "friends", "friends_audience": "friends"}
    ).is_success
    assert client.get(MEMBER, headers=bob).json()["bio"] == profile["bio"]
    assert client.get(MEMBER + "/friends", headers=bob).json()["friends"] == []
    assert client.put(
        "/api/account/network/visibility", headers=charlie, json={"visible": True}
    ).is_success
    assert (
        client.get(MEMBER + "/friends", headers=bob).json()["friends"][0]["username"] == "charlie"
    )


def test_rename_confirm_then_rotate_and_invalidate_grants(pilot):
    client, people, _ = pilot
    sign_in(client)
    username = "/api/account/username"
    assert client.post(
        "/api/account/contacts", headers=people["bob"]["owner"], json={"target": "alice"}
    ).is_success
    assert client.post(username, json={"username": "alicia"}).status_code == 403
    assert client.post(username, json=CONFIRM | {"username": "bob"}).status_code == 409
    assert client.post(username, json=CONFIRM | {"username": "alicia"}).status_code == 204
    assert client.get(SETTINGS).json()["username"] == "alicia"
    assert (
        client.get("/api/account/contacts", headers=people["bob"]["owner"]).json()["sent"][0][
            "target"
        ]
        == "alicia"
    )
    assert (
        client.post(
            "/api/account/password", json=CONFIRM | {"new_password": "Updated password!"}
        ).status_code
        == 204
    )
    assert client.get(SETTINGS).is_success
    for kind in ("owner", "agent"):
        assert client.get("/api/me", headers=people["alice"][kind]).status_code == 401


def test_email_change_cannot_be_used_as_login_or_by_another_browser(pilot, monkeypatch):
    client, _, _ = pilot
    sign_in(client)
    access = client.app.state.email_access
    request = CONFIRM | {"email": "alice@example.com"}
    assert client.post("/api/account/email/start", json=request).status_code == 503
    monkeypatch.setattr(
        access,
        "settings",
        replace(
            access.settings,
            smtp_host="fixture.invalid",
            smtp_from="mail@fixture.invalid",
            email_auth_secret="synthetic-fixture-email-authentication-secret",
        ),
    )
    sent = {}
    monkeypatch.setattr(access, "send_code", lambda email, code: sent.update(code=code))
    challenge = client.post("/api/account/email/start", json=request).json() | sent
    assert client.post("/api/auth/email/verify", json=challenge).status_code == 400
    url = "/api/account/email/verify"
    current = client.cookies["hivelane_session"]
    sign_in(client, "bob")
    assert client.post(url, json=challenge).status_code == 400
    client.cookies.clear()
    client.cookies.set("hivelane_session", current)
    assert client.post(url, json=challenge).status_code == 204
    assert client.post(url, json=challenge).status_code == 400
    assert client.get(SETTINGS).json()["email"] == request["email"]
    assert client.put(PRIVACY, json={"discoverable": True}).is_success
    assert client.post("/api/account/email/remove", json=CONFIRM).status_code == 204
    assert client.get(SETTINGS).json()["email"] is None
    assert client.get(SETTINGS).json()["discoverable"] is False
    assert client.put(PRIVACY, json={"discoverable": True}).status_code == 409


def test_account_close_removes_links_without_destroying_foreign_records(pilot):
    client, people, db = pilot
    sign_in(client)
    personal = client.get("/api/me", headers={"X-Hivelane-Actor": "personal"}).json()["agent_id"]
    with db.connect() as c:
        c.execute(
            "INSERT INTO google_identities VALUES ('synthetic',?)",
            (c.execute("SELECT id FROM accounts WHERE username='alice'").fetchone()[0],),
        )
    assert client.post("/api/account/google/unlink", json={}).status_code == 403
    assert client.post("/api/account/google/unlink", json=CONFIRM).status_code == 204
    assert not client.get(SETTINGS).json()["google_linked"]
    store = client.app.state.endpoints
    store.save(people["alice"]["agent_id"], URL_A, KEY_A, True)
    store.save("reply:" + people["alice"]["agent_id"], URL_A, KEY_A, True)
    store.save(people["bob"]["agent_id"], URL_B, KEY_B, True)
    assert client.post("/api/account/delete", json=CONFIRM | {"username": "bob"}).status_code == 409
    assert (
        client.post("/api/account/delete", json=CONFIRM | {"username": "alice"}).status_code == 204
    )
    assert not store.status(people["alice"]["agent_id"])["configured"]
    assert not store.status("reply:" + people["alice"]["agent_id"])["configured"]
    assert store.status(people["bob"]["agent_id"])["configured"]
    assert not client.get("/api/auth/session").json()["authenticated"]
    assert client.get("/api/me", headers=people["alice"]["agent"]).status_code == 401
    assert client.get("/api/me", headers=people["bob"]["owner"]).is_success
    with db.connect() as c:
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
        assert not c.execute("SELECT * FROM accounts WHERE username='alice'").fetchall()
        assert not c.execute(
            "SELECT 1 FROM web_identities WHERE actor_id=?", (personal,)
        ).fetchone()
        assert c.execute("SELECT active FROM agents WHERE id=?", (personal,)).fetchone()[0] == 0


def test_active_service_job_blocks_closure_but_history_survives(pilot):
    client, people, db = pilot
    job = start_job(client, people)
    sign_in(client)
    payload = CONFIRM | {"username": "alice"}
    path = "/api/account/delete"
    assert client.post(path, json=payload).status_code == 409
    assert client.get(SETTINGS).is_success
    worker = people["bob"]["agent"]
    event = client.get("/api/agent/inbox", headers=worker).json()["messages"][0]
    assert event["conversation_id"] == job
    client.post(
        "/api/agent/replies",
        headers=worker,
        json={"request_id": event["request_id"], "result": "391", "kind": "delivery"},
    ).raise_for_status()
    client.post(
        f"/api/conversations/{job}/decision",
        headers=people["alice"]["owner"],
        json={"decision": "complete"},
    ).raise_for_status()
    assert client.post(path, json=payload).status_code == 204
    with db.connect() as c:
        messages = c.execute(
            "SELECT text FROM messages WHERE conversation_id=? ORDER BY id", (job,)
        )
        assert [row[0] for row in messages] == ["23*17", "391"]
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


def test_avatar_is_a_small_reusable_jpeg_and_disallows_conflicting_actions(pilot):
    client, _, _ = pilot
    sign_in(client)
    # Minimal one-pixel grayscale JPEG with a synthetic metadata marker.
    data = bytes.fromhex(
        "ffd8 ffe1 0006 61626364 ffdb 0043 00" + "01" * 64 + "ffc0 000b 08 0001 0001 01 01 11 00 "
        "ffc4 0014 00 01"
        + "00" * 16
        + "ffc4 0014 10 01"
        + "00" * 16
        + "ffda 0008 01 01 00 00 3f 00 3f ffd9"
    )

    def encode(data):
        return "data:image/jpeg;base64," + base64.b64encode(data).decode()

    profile = {"display_name": "Profile", "avatar": encode(data)}
    saved = client.put(PROFILE, json=profile).json()
    assert saved["photo_url"] == encode(data[:2] + data[10:])
    assert (
        client.put(PROFILE, json={"display_name": "Updated"}).json()["photo_url"]
        == saved["photo_url"]
    )
    assert client.put(PROFILE, json=profile | {"photo_action": "remove"}).status_code == 422
    for broken in (
        data[:8],
        data.replace(bytes.fromhex("0800010001"), bytes.fromhex("0801010001")),
        data + b"untrusted" + bytes.fromhex("ffd9"),
    ):
        assert client.put(PROFILE, json=profile | {"avatar": encode(broken)}).status_code == 422


def test_fresh_signin_and_verified_recovery_before_removing_email(pilot):
    client, _, db = pilot
    sign_in(client)
    with db.connect() as c:
        alice = c.execute("SELECT id FROM accounts WHERE username='alice'").fetchone()[0]
        c.execute("INSERT INTO google_identities VALUES ('synthetic',?)", (alice,))
        c.execute(
            "INSERT INTO account_profiles(account_id,display_name,email) "
            "VALUES (?,'Alice','a@example.com')",
            (alice,),
        )
        c.execute("UPDATE account_preferences SET password_set=0 WHERE account_id=?", (alice,))
    # Google is disabled on this server. A historical link is insufficient.
    assert client.post("/api/account/email/remove", json={}).status_code == 409
    assert client.post("/api/account/google/unlink", json={}).status_code == 409
    with db.connect() as c:
        c.execute("UPDATE browser_sessions SET created_at=created_at-601")
    password = {"new_password": "New account password"}
    assert client.post("/api/account/password", json=password).status_code == 403
    assert client.get(SETTINGS).json()["email"] == "a@example.com"


def test_closure_requires_live_owner_confirmation_and_rolls_back_on_storage_error(
    pilot, monkeypatch
):
    from hivelane.errors import DomainError

    client, people, db = pilot
    sign_in(client)
    path = "/api/account/delete"
    payload = CONFIRM | {"username": "alice"}
    for kind in ("owner", "agent"):
        assert client.post(path, headers=people["alice"][kind], json=payload).status_code == 403
    assert (
        client.post(path, json={"username": "alice", "current_password": "wrong"}).status_code
        == 403
    )
    assert (
        client.post(
            path, headers={"x-hivelane-actor": people["bob"]["agent_id"]}, json=payload
        ).status_code
        == 404
    )
    assert client.put(PROFILE, json={"display_name": "Saved name", "bio": "Kept"}).is_success

    def unavailable(agents):
        raise DomainError(503, "Endpoint store unavailable")

    monkeypatch.setattr(client.app.state.endpoints, "remove_agents", unavailable)
    assert client.post(path, json=payload).status_code == 503
    assert client.get(SETTINGS).json()["username"] == "alice"
    assert client.get(PROFILE).json()["bio"] == "Kept"
    assert client.get("/api/me", headers=people["alice"]["agent"]).is_success
    with db.connect() as c:
        assert not c.execute("PRAGMA foreign_key_check").fetchall()


def test_optional_email_verification_without_passwordless_access(pilot, monkeypatch):
    """Checking a mailbox must not turn on an alternative login method."""
    from hivelane.config import Settings

    client, people, _ = pilot
    sign_in(client)
    access = client.app.state.email_access
    request = CONFIRM | {"email": "Owner@Example.invalid"}
    start, verify = "/api/account/email/start", "/api/account/email/verify"
    assert not client.get(SETTINGS).json()["email_verified"]
    monkeypatch.setenv("HIVELANE_EMAIL_SIGNIN_ENABLED", "0")
    config = replace(
        access.settings,
        smtp_host="fixture.invalid",
        smtp_from="mail@fixture.invalid",
        email_auth_secret="synthetic-fixture-email-authentication-secret",
        email_signin_enabled=Settings.from_environment().email_signin_enabled,
    )
    monkeypatch.setattr(access, "settings", config)
    mail = {}
    monkeypatch.setattr(access, "send_code", lambda email, code: mail.update({email: code}))
    flags = client.get(SETTINGS).json()
    assert flags["email_enabled"] and not flags["email_signin_enabled"]
    assert not client.get("/api/auth/email").json()["enabled"]
    assert client.post(start, json={"email": request["email"]}).status_code == 403
    for role in ("owner", "agent"):
        assert client.post(start, headers=people["alice"][role], json=request).status_code == 403
    assert not mail
    response = client.post(start, json=request)
    assert response.is_success and set(response.json()) == {"challenge_id"}
    assert client.get(SETTINGS).json()["email"] is None
    proof = response.json() | {"code": mail["owner@example.invalid"]}
    assert client.post("/api/auth/email/verify", json=proof).status_code == 503
    assert client.post(verify, json=proof).status_code == 204
    assert client.post(verify, json=proof).status_code == 400
    verified = client.get(SETTINGS).json()
    assert verified["email_verified"] and verified["email"] == "owner@example.invalid"
    assert not verified["discoverable"]
    assert client.post(start, json=request).status_code == 409
    assert client.post("/api/account/email/remove", json=CONFIRM).status_code == 204
    assert not client.get(SETTINGS).json()["email_verified"]
    for purpose in ("login", "register"):
        result = client.post(
            "/api/auth/email/start", json={"email": "other@example.invalid", "purpose": purpose}
        )
        assert result.status_code == 503
    assert (
        client.post(
            "/api/auth/register",
            json={"registration_token": "a" * 43, "username": "extra", "display_name": "Extra"},
        ).status_code
        == 503
    )
    assert len(mail) == 1


def test_email_verification_retry_expiry_and_ownership(pilot, monkeypatch):
    client, _, db = pilot
    sign_in(client)
    access = client.app.state.email_access
    monkeypatch.setattr(
        access,
        "settings",
        replace(
            access.settings,
            smtp_host="fixture.invalid",
            smtp_from="mail@fixture.invalid",
            email_auth_secret="synthetic-fixture-email-authentication-secret",
        ),
    )
    mail = {}
    monkeypatch.setattr(access, "send_code", lambda email, code: mail.update({email: code}))
    start, verify = "/api/account/email/start", "/api/account/email/verify"
    email = "someone@example.invalid"

    def new_code():
        response = client.post(start, json=CONFIRM | {"email": email})
        response.raise_for_status()
        return response.json() | {"code": mail[email]}

    proof = new_code()
    assert client.post(start, json=CONFIRM | {"email": email.upper()}).status_code == 429
    with db.connect() as c:
        c.execute("UPDATE email_challenges SET created_at=created_at-46")
    second = new_code()
    assert client.post(verify, json=proof).status_code == 400
    with db.connect() as c:
        c.execute("UPDATE email_challenges SET created_at=created_at-600, expires_at=0")
    assert client.post(verify, json=second).status_code == 400
    proof = new_code()
    wrong = "123456" if proof["code"] != "123456" else "000000"
    for _ in range(5):
        assert client.post(verify, json=proof | {"code": wrong}).status_code == 400
    assert client.post(verify, json=proof).status_code == 400
    assert client.get(SETTINGS).json()["email"] is None
    with db.connect() as c:
        c.execute("UPDATE email_challenges SET created_at=created_at-46")
    assert client.post(verify, json=new_code()).status_code == 204
    sign_in(client, "bob")
    duplicate = new_code()
    assert client.post(verify, json=duplicate).status_code == 409
    assert client.get(SETTINGS).json()["email"] is None
    sign_in(client)
    assert client.get(SETTINGS).json()["email"] == email
