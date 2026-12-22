"""Hosted OAuth grants allow a web handoff only. No social graph lookup."""

from typing import Annotated

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from hivelane.errors import DomainError
from hivelane.modules.identity.invite_handoff import agent_handoff, limit_preview

INVITE_ENTRY = (
    "For a friend invitation (/app#network/invite/ or an invite code), "
    "call preview_friend_invite first, including after sign-in. "
    "Use the entire original invitation link including its fragment as code. "
    "If given only a code, use it. Follow next_step privately in the user's language. "
    "Skip identity, role questions and setup. Only the two owners can send and accept on "
    "the web. For all other tasks: "
)


def add_invite_tool(server, client, origin):
    @server.tool(
        structured_output=True,
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    def preview_friend_invite(
        code: Annotated[
            str,
            Field(
                description=(
                    "Original /app#network/invite/ link including its full fragment. "
                    "Use a plain code only when the user provided no link."
                )
            ),
        ],
        ctx: Context,
    ) -> dict[str, str]:
        """Check a Hivelane friend invitation, including one received before or after sign-in.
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
