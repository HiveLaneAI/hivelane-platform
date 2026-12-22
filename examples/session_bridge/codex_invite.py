"""Client-side example for Codex App Server. Hold the first turn until OAuth and MCP
are ready. No listener, retries, extra prompts or automatic connector installation.
"""

from urllib.parse import urlsplit

from hivelane.errors import DomainError
from hivelane.modules.identity.invite_handoff import parse_invitation


class PendingInvite:
    """One unsent paste for a user-approved server and thread. Keep only in memory."""

    def __init__(self, thread_id, login_id, server, endpoint, text):
        # Get endpoint from trusted client configuration, never from pasted text.
        url = urlsplit(endpoint)
        origin = f"{url.scheme}://{url.netloc}"
        local = url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}
        if (
            not all((thread_id, login_id, server, url.hostname))
            or url.username is not None
            or (url.scheme != "https" and not local)
            or endpoint != origin + "/mcp"
        ):
            raise ValueError("Expected a thread, a login and a trusted MCP server")
        lines = text.splitlines()
        if (
            len(lines) != 3
            or lines[0] != "Let’s connect on Hivelane."
            or lines[2] != "MCP · " + endpoint
            or not lines[1].startswith(origin + "/app#network/invite/")
        ):
            raise ValueError("Expected one private invitation from the selected server")
        try:
            _, reference = parse_invitation(lines[1], origin)
        except DomainError:
            raise ValueError("Invalid invitation link") from None
        if not reference:
            raise ValueError("Expected a private link from Copy for agent")
        self.thread = thread_id
        self.login = login_id
        self.server = server
        self.endpoint = endpoint
        self._text = text
        self._authorized = self._ready = self._checking = False

    def cancel(self):
        """Discard on timeout, RPC error, cancellation, account switch or thread closure."""
        self._text = None

    def notify(self, method, params):
        """Return mcpServerStatus/list parameters once, after both matching events."""
        if not self._text or (params.get("threadId"), params.get("name")) != (
            self.thread,
            self.server,
        ):
            return None
        if method == "mcpServer/oauthLogin/completed" and params.get("loginId") == self.login:
            if params.get("success") is not True:
                self.cancel()
                return None
            self._authorized = True
        elif method == "mcpServer/startupStatus/updated":
            self._ready = params.get("status") == "ready"
        if self._authorized and self._ready and not self._checking:
            self._checking = True
            return {"threadId": self.thread, "serverName": self.server}

    def start(self, inventory):
        """Consume the matching inventory response. Return turn/start parameters at most once."""
        if not self._text or not self._checking:
            return None
        text = self._text
        self.cancel()
        rows = inventory.get("data", [])
        if not self._ready or len(rows) != 1 or inventory.get("nextCursor"):
            return None
        row = rows[0]
        preview = (row.get("tools") or {}).get("preview_friend_invite") or {}
        if (
            row.get("name") == self.server
            and row.get("httpUrl") == self.endpoint
            and row.get("authStatus") == "oAuth"
            and row.get("runtimeStatus") == "connected"
            and not row.get("toolsError")
            and (preview.get("annotations") or {}).get("readOnlyHint") is True
        ):
            return {
                "threadId": self.thread,
                "input": [{"type": "text", "text": text, "text_elements": []}],
            }
