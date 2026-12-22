"""Hosted OAuth grants allow a web handoff only. No social graph lookup."""

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from hivelane.errors import DomainError
from hivelane.modules.identity.invite_handoff import handoff, limit_preview


def add_invite_tool(server, client, origin):
    @server.tool(
        structured_output=True,
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def preview_friend_invite(code: str, ctx: Context) -> dict[str, str]:
        """Check the format of a Hivelane friend invite code or a link from this instance.
        Give the owner the returned confirmation URL privately. Only the owner can verify
        the people and invitation in the browser. Never send a friend request or use contact.
        Requires hivelane:discover. If unavailable, direct the owner to My network.
        """
        try:
            # Parsing a link must not enqueue a refresh of connected contact sources.
            row = client.grant("hivelane:discover", record_activity=False)
            request = ctx.request_context.request
            peer = request.client.host if request and request.client else "unknown"
            limit_preview(client.oauth.database, row["account_id"], peer)
            return handoff(code, origin)
        except DomainError as exc:
            raise ToolError(exc.detail) from None
