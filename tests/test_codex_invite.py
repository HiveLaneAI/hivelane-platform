"""Offline replay of a Codex App Server client holding one unsent invite during OAuth."""

from pathlib import Path

import pytest

SERVER = "hivelane"
ENDPOINT = "https://example.test/mcp"
TEXT = (
    "Let’s connect on Hivelane.\n"
    "https://example.test/app#network/invite/7KMP-4TQW-8NXR.abcdefghijklmnopqrstuv\n"
    "MCP · https://example.test/mcp"
)
LOGIN = "mcpServer/oauthLogin/completed"
STATUS = "mcpServer/startupStatus/updated"
OK = {"name": SERVER, "threadId": "a", "loginId": "current", "success": True}
READY = {"name": SERVER, "threadId": "a", "status": "ready"}
CATALOG = {
    "name": SERVER,
    "httpUrl": ENDPOINT,
    "runtimeStatus": "connected",
    "authStatus": "oAuth",
    "tools": {"preview_friend_invite": {"annotations": {"readOnlyHint": True}}},
}


@pytest.fixture
def pending(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "examples"))
    from session_bridge.codex_invite import PendingInvite

    return PendingInvite("a", "current", SERVER, ENDPOINT, TEXT)


@pytest.mark.parametrize("reverse", [False, True])
def test_login_and_ready_release_one_unchanged_message(pending, reverse):
    for event in (OK | {"threadId": "b"}, OK | {"loginId": "old"}, OK | {"name": "another"}):
        assert pending.notify(LOGIN, event) is None
    assert pending.notify(STATUS, READY | {"threadId": "b"}) is None
    assert pending.notify(STATUS, READY | {"name": "another"}) is None
    assert pending.notify(STATUS, READY | {"status": "failed"}) is None  # before sign-in
    events = [(LOGIN, OK), (STATUS, READY)]
    if reverse:
        events.reverse()
    first, second = events
    assert pending.notify(*first) is None
    assert pending.notify(*first) is None
    assert pending.notify(*second) == {"threadId": "a", "serverName": SERVER}
    assert pending.notify(*second) is None
    assert pending.start({"data": [CATALOG]}) == {
        "threadId": "a",
        "input": [{"type": "text", "text": TEXT, "text_elements": []}],
    }
    assert pending.start({"data": [CATALOG]}) is None
    assert pending.notify(LOGIN, OK) is None
    assert pending.notify(STATUS, READY) is None


@pytest.mark.parametrize(
    "change",
    [
        {"name": "wrong"},
        {"runtimeStatus": "authenticationRequired"},
        {"httpUrl": "https://unrelated.test/mcp"},
        {"authStatus": "notLoggedIn"},
        {"tools": {}},
        {"tools": {"preview_friend_invite": {"annotations": {"readOnlyHint": False}}}},
        {"toolsError": "failed"},
    ],
)
def test_catalog_change_discards_invite(pending, change):
    assert pending.start({"data": [CATALOG]}) is None
    pending.notify(LOGIN, OK)
    pending.notify(STATUS, READY)
    assert pending.start({"data": [CATALOG | change]}) is None
    assert pending.start({"data": [CATALOG]}) is None


def test_cancel_or_deny_discards_pending_turn(pending):
    pending.notify(LOGIN, OK | {"success": False})
    assert pending.notify(LOGIN, OK) is None
    assert pending.notify(STATUS, READY) is None
    assert pending.start({"data": [CATALOG]}) is None
    pending.cancel()


def test_cancel_while_loading_catalog(pending):
    pending.notify(LOGIN, OK)
    pending.notify(STATUS, READY)
    pending.cancel()
    assert pending.start({"data": [CATALOG]}) is None


def test_only_accept_matching_private_invite(pending):
    for text in (
        TEXT + "\nOther message",
        TEXT.replace("example.test", "other.test", 1),
        TEXT.replace("MCP · https", "MCP · http"),
        TEXT.replace(".abcdefghijklmnopqrstuv", ""),
        TEXT.replace(".abcdefghijklmnopqrstuv", ".bad"),
    ):
        with pytest.raises(ValueError):
            type(pending)("a", "current", SERVER, ENDPOINT, text)
