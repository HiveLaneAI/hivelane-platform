"""Hosted OAuth approval only delegates an Agent's scopes, even for administrators."""

from dataclasses import replace

from test_account_roles import LOG, action, roster
from test_account_settings import BROWSER
from test_mcp_events import auth, rpc
from test_mcp_http import PASSWORD
from test_mcp_http import hosted as hosted


def test_hosted_oauth_has_no_administrator_authority(hosted):
    web, _, _, settings = hosted
    web.app.state.settings = replace(settings, admin_users=("alice",))
    token = auth(hosted)
    web.headers.update(BROWSER)
    assert web.post("/api/auth/login", json=dict(username="alice", password=PASSWORD)).is_success
    path, grant = action(web, roster(web)["bob"])
    identity = rpc(web, token, "tools/call", {"name": "identity", "arguments": {}})
    assert identity["result"]["structuredContent"]["username"] == "alice"
    tools = rpc(web, token, "tools/list")["result"]["tools"]
    assert all("admin" not in t["name"] and "account_role" not in t["name"] for t in tools)
    bearer = {"Authorization": "Bearer " + token}
    assert web.put(path, headers=bearer, json=grant).status_code in (401, 403)
    assert web.get(LOG, headers=bearer).status_code in (401, 403)
    assert web.get(LOG).json()["changes"] == []
