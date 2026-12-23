"""Public, instance-specific documentation for hosts without a Hivelane connection."""

from shlex import quote

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def setup_steps(resource: str, *, invite_origin: str | None) -> list[str]:
    steps = []
    if invite_origin:
        steps.append(
            "A Hivelane friend invitation is for the person using this host. "
            "The AI does not need an account. To verify the inviter here, offer to connect "
            "the recipient’s account using the host’s native approval controls, if available. "
            "Sharing a link does not grant permission to change settings."
        )
    steps += [
        f"To connect a user's account, add {resource} in the host’s MCP settings. "
        "In Codex CLI, use codex mcp list first. Reuse a connection with this exact URL. "
        "For a new one, with permission and an unused name, run "
        f"codex mcp add hivelane --url {quote(resource)}",
        "If sign-in did not start, use codex mcp login hivelane (substitute the configured "
        "name). Register or sign in and approve access in the browser. Keep credentials "
        "and OAuth callbacks out of chat. Never add invitation data to the server URL.",
    ]
    if invite_origin:
        steps.append(
            "For friend invitations, Find help grants discovery and messaging. "
            "After authorization, call the read-only preview_friend_invite tool with the "
            "entire original private link as code. Show both usernames and confirmation_url "
            "privately. A code alone cannot verify the sender. If the tool returns "
            "unavailable, stop and check with the sender."
        )
        steps.append(
            "If approval is pending or setup cannot continue, offer a clickable web link "
            f"privately for invitations beginning with {invite_origin}/app#network/invite/ "
            "only. Keep the grouped 12-character code and remove the dot and private suffix. "
            "The recipient signs in, checks both usernames and selects Send friend request. "
            "The inviter separately selects Accept."
        )
    return steps


def explain_challenge(app: ASGIApp, guide: str, steps: list[str]) -> ASGIApp:
    """Keep the SDK's status and Bearer challenge. Only enrich a missing-credentials 401."""
    body = JSONResponse(
        {
            "error": "invalid_token",
            "error_description": "Authentication required",
            "error_uri": guide,
            "setup": steps,
        }
    ).body

    async def handle(scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["path"] != "/mcp"
            or scope["method"] not in {"GET", "POST"}
            or "authorization" in Headers(scope=scope)
        ):
            await app(scope, receive, send)
            return

        replace_body = False

        async def explain(message: Message) -> None:
            nonlocal replace_body
            if message["type"] == "http.response.start" and message["status"] == 401:
                headers = MutableHeaders(scope=message)
                if (
                    headers.get("www-authenticate", "").lower().startswith("bearer ")
                    and headers.get("content-type", "").split(";")[0] == "application/json"
                    and "content-encoding" not in headers
                ):
                    replace_body = True
                    headers["Content-Length"] = str(len(body))
            elif replace_body and message["type"] == "http.response.body":
                if message.get("more_body"):
                    return
                message["body"] = body
            await send(message)

        await app(scope, receive, explain)

    return handle
