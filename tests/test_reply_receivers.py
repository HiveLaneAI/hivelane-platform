"""A reply webhook stops when the connection that registered it is revoked."""

import pytest
from test_endpoints import KEY_A, KEY_B, URL_A, URL_B
from test_mcp_events import auth
from test_mcp_events import enabled as enabled
from test_mcp_http import hosted as hosted
from test_mcp_job_roundtrip import tool
from test_worker_authorization import publish, send

from hivelane.delivery import DeliveryWorker

HEADERS = {"Accept": "application/json, text/event-stream"}


class Requester:
    """Alice's Agent has two connections. The newer one registers the reply webhook."""

    def __init__(self, env):
        self.env = env
        self.client, self.people, self.db, _ = env
        self.alice, self.bob = self.people["alice"], self.people["bob"]
        self.path = f"/api/bot/reply-webhook/{self.alice['agent_id']}"
        # Delivery uses the oldest live grant, so revoking the newer one must be enough.
        self.other, self.other_grant = self.connect()
        self.token, self.grant = self.connect()
        self.events = []
        self.worker = DeliveryWorker(
            self.db,
            self.client.app.state.endpoints.path,
            lambda url, key, event: self.events.append((url, event)) or 200,
        )
        self.sent = 0

    def connect(self):
        token = auth(self.env)
        tool(self.env, token, "identity")
        with self.db.connect() as c:
            grant = c.execute("SELECT id FROM oauth_grants ORDER BY rowid DESC").fetchone()[0]
        return token, grant

    def register(self, token, url=URL_A, key=KEY_A):
        response = self.client.post(
            "/mcp",
            headers=HEADERS
            | {
                "Authorization": "Bearer " + token,
                "X-Hivelane-Reply-URL": url,
                "X-Hivelane-Reply-Key": key,
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "register_reply_webhook", "arguments": {}},
            },
        )
        response.raise_for_status()
        return response.json()["result"]

    def save(self, **fields):
        body = {"url": URL_A, "enabled": True, **fields}
        response = self.client.put(self.path, headers=self.alice["owner"], json=body)
        response.raise_for_status()
        return response.json()["delivery"]["state"]

    def revoke(self, grant):
        """Use the same request as Revoke connection in the owner's settings."""
        self.client.delete(
            f"/api/auth/connections/{grant}", headers=self.alice["owner"]
        ).raise_for_status()

    def deliver(self):
        """Return the text of each message the webhook receives."""
        before = len(self.events)
        while self.worker.run_once():
            pass
        return [event["request"] for _, event in self.events[before:]]

    def verify(self):
        with self.db.connect() as c:
            # Skip the 15-second pause between connection tests.
            c.execute("UPDATE deliveries SET next_attempt_at=0 WHERE status='pending'")
        assert self.deliver() == [self.events[-1][1]["request"]]
        request = self.events[-1][1]["request_id"]
        tool(self.env, self.other, "reply", request_id=request, result="Connection received.")
        assert self.state() == "verified"

    def state(self):
        agents = self.client.get("/api/v1/identity/agents", headers=self.alice["owner"]).json()
        agent = next(a for a in agents["agents"] if a["id"] == self.alice["agent_id"])
        listed = agent["delivery_channels"]["requester"]["state"]
        check = self.client.get(self.path + "/check", headers=self.alice["owner"]).json()
        assert check["state"] == listed
        assert agent["requester_verified"] == check["communication_ready"] == (listed == "verified")
        return listed

    def start(self):
        order = send(self.client, self.people, service_id=publish(self.client, self.bob))
        order.raise_for_status()
        self.thread = order.json()["conversation"]["id"]
        self.path_messages = f"/api/conversations/{self.thread}/messages"

    def answer(self, text):
        """Bob writes to Alice, whose Agent should hear about it through the webhook."""
        self.sent += 1
        self.client.post(
            self.path_messages,
            headers=self.bob["owner"],
            json={"text": text, "client_message_id": f"answer-{self.sent}"},
        ).raise_for_status()

    def history(self):
        rows = self.client.get(self.path_messages, headers=self.alice["owner"]).json()["messages"]
        return [row["text"] for row in rows]


@pytest.fixture
def requester(enabled):
    r = Requester(enabled)
    assert not r.register(r.token).get("isError")
    r.verify()
    r.start()
    r.answer("Before")
    assert r.deliver() == ["Before"]
    return r


def test_revoked_connection_stops_receiving_replies(requester):
    r = requester
    # One reply is already queued for the old receiver when the owner revokes it.
    r.answer("Queued private detail")
    r.revoke(r.grant)
    r.answer("Later private detail")
    assert r.deliver() == []
    assert r.history()[-2:] == ["Queued private detail", "Later private detail"]
    assert r.state() == "revoked"
    status = tool(r.env, r.other, "reply_notification_status")
    assert status["delivery"] == {"state": "revoked"} and not status["communication_ready"]
    assert "was revoked" in status["next_step"]
    # A new test cannot revive the receiver until someone saves or registers it again.
    retry = r.client.post(r.path + "/check", headers=r.alice["owner"])
    assert retry.status_code == 409 and "revoked" in retry.json()["detail"]


@pytest.mark.parametrize("by", ["owner", "connection"])
def test_same_receiver_can_be_kept_after_a_new_test(requester, by):
    r = requester
    r.revoke(r.grant)
    r.answer("Missed")
    assert r.deliver() == []
    if by == "owner":
        assert r.save() == "pending"
    else:
        for _ in range(2):
            saved = r.register(r.other)
            assert saved["structuredContent"]["delivery"] == {"state": "pending"}
    r.verify()
    r.answer("After")
    assert r.deliver() == ["After"]
    r.connect()
    r.revoke(r.other_grant)
    r.answer("Last")
    # The new registration belongs to whoever made it.
    assert r.deliver() == (["Last"] if by == "owner" else [])


def test_pausing_or_reusing_a_receiver_keeps_its_connection(requester):
    r = requester
    assert not r.register(r.other).get("isError")
    assert r.save(enabled=False) == "configure"
    r.save()
    r.verify()
    r.answer("Resumed")
    assert r.deliver() == ["Resumed"]
    r.revoke(r.grant)
    r.answer("Later private detail")
    assert r.deliver() == [] and r.state() == "revoked"


@pytest.mark.parametrize("case", ["other_revoked", "refresh_expired", "owner_saved", "upgraded"])
def test_only_revoking_the_registering_connection_stops_replies(requester, case):
    r = requester
    url = URL_A
    if case == "other_revoked":
        r.revoke(r.other_grant)
    elif case == "refresh_expired":
        with r.db.connect() as c:
            c.execute("UPDATE oauth_tokens SET expires_at=0 WHERE grant_id=?", (r.grant,))
    elif case == "owner_saved":
        url = URL_B
        r.save(url=URL_B, token=KEY_B)
        r.verify()
        r.revoke(r.grant)
    else:
        # A webhook saved before schema 43 has no record of who registered it.
        with r.db.connect() as c:
            c.execute("DROP TABLE reply_receivers")
            c.execute("UPDATE schema_metadata SET value='42' WHERE key='version'")
        r.db.initialize()
        r.revoke(r.grant)
    r.answer("Still delivered")
    assert r.deliver() == ["Still delivered"]
    assert r.events[-1][0] == url and r.state() == "verified"
