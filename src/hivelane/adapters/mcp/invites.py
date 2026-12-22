"""Hosted OAuth grants allow a web handoff only. No social graph lookup."""

from typing import Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from hivelane.errors import DomainError
from hivelane.modules.identity.invite_handoff import agent_handoff, handoff, limit_preview

INVITE_ENTRY = (
    " For a friend invitation, include the original code or local link as friend_invite "
    "and the supplied invite_ref if present, even after sign-in. Handle that invitation "
    "first. Skip all other setup and role questions."
)


def _limit(client, row, ctx):
    request = ctx.request_context.request
    peer = request.client.host if request and request.client else "unknown"
    limit_preview(client.oauth.database, row["account_id"], peer)


def invite_identity(client, origin):
    def identity(
        ctx: Context, friend_invite: str | None = None, invite_ref: str | None = None
    ) -> dict[str, Any]:
        if friend_invite is None and invite_ref is None:
            return client.verify_identity()
        try:
            row = client.grant(record_activity=False)
            if "hivelane:discover" not in row["granted_scopes"]:
                result = {
                    "status": "permission_required",
                    "next_step": (
                        "Open the original invitation privately in My network to check both "
                        "accounts. No need to change this connection's permissions."
                    ),
                }
            else:
                _limit(client, row, ctx)
                result = agent_handoff(client.oauth.database, origin, friend_invite, invite_ref)
            return {
                **client.identity_fields(row),
                "setup_purpose": row["setup_purpose"],
                "setup_state": "friend_invite",
                "friend_invite": result,
                "next_step": result["next_step"] + " Stop here. Skip all other setup.",
            }
        except DomainError as exc:
            raise ToolError(exc.detail) from None

    return identity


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
            _limit(client, row, ctx)
            return handoff(code, origin)
        except DomainError as exc:
            raise ToolError(exc.detail) from None
