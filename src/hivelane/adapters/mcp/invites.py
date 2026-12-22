"""Hosted OAuth grants allow a web handoff only. No social graph lookup."""

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from hivelane.errors import DomainError
from hivelane.modules.identity.invite_handoff import agent_handoff, limit_preview

INVITE_ENTRY = (
    "For a Hivelane friend invitation, call preview_friend_invite first. "
    "Pass the entire original invitation link including its fragment as code. "
    "If only a code was provided, pass that code. Follow next_step privately in the "
    "user's language. Do not call identity, set up services or ask role questions for an "
    "invitation. Only the two people can send and accept in their browsers. "
    "For other tasks, use normal setup. "
)


def add_invite_tool(server, client, origin):
    @server.tool(
        structured_output=True,
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def preview_friend_invite(code: str, ctx: Context) -> dict[str, str]:
        """Preview a friend invitation as the first and only step for this task.
        Supply the entire original invitation link including its fragment as code.
        Share the returned confirmation_url privately. A plain code gives only a link.
        Skip identity and connection setup. Never send or accept or use contact.
        Requires hivelane:discover. If unavailable, direct the owner to My network.
        """
        try:
            # Parsing a link must not enqueue a refresh of connected contact sources.
            row = client.grant("hivelane:discover", record_activity=False)
            request = ctx.request_context.request
            peer = request.client.host if request and request.client else "unknown"
            limit_preview(client.oauth.database, row["account_id"], peer)
            return agent_handoff(client.oauth.database, origin, code, row["username"])
        except DomainError as exc:
            raise ToolError(exc.detail) from None
