"""Public, instance-specific documentation for hosts without a Hivelane connection."""

from shlex import quote

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def setup_steps(resource: str, *, invite_origin: str | None, events: bool) -> list[str]:
    """Before OAuth, describe options without trusting a client name or granting a role."""
    steps = []
    if invite_origin:
        steps.append(
            "A Hivelane friend invitation is for the person using this host. "
            "The AI does not need an account. To verify the inviter here, offer to connect "
            "the recipient’s account using the host’s native approval controls, if available. "
            "Sharing a link does not grant permission to change settings."
        )
    steps += [
        f"Reuse the exact MCP URL {resource} in the host's MCP settings. "
        "Get permission before changing settings. Use an unused name for a new connection. "
        "Substitute the actual name below. Approve access in the browser. Keep credentials "
        "and OAuth callbacks out of chat. Never add invitation data to the URL.",
        "In Claude Code, check claude mcp list. If the Hivelane plugin was just installed, "
        "let it load automatically. Do not add another server. Before ending the turn, "
        "explain /mcp sign-in and give this reminder in the user's language: "
        "'After the plugin shows connected, if the task is still idle, send Continue (繼續) "
        "once in this same chat. No need to resend the task.' "
        "Do not ask again if work has resumed. On continuation, check for an existing "
        "request before sending. Never repeat an order.\n"
        "Without the plugin, for a new connection use the native "
        "permission dialog or AskUserQuestion. Only on approval run "
        f"claude mcp add --transport http --scope local hivelane {quote(resource)}\n"
        "After adding, use ToolSearch in this same chat for the server's tools. "
        "If missing, check for a native MCP reload action now. If available and authorized, "
        "use it once. /reload-plugins is a user command in Claude Code 2.1.358. "
        "Do not run it via Skill, Bash or simulated input. "
        "For sign-in use /mcp if listed. Otherwise the user can run "
        "claude mcp login hivelane in an interactive terminal in the same directory. "
        "Do not run login in a non-interactive shell. After sign-in or reload, check tools "
        "again in this chat. A separate CLI does not prove this chat loaded them. "
        "If available, continue the authorized task without asking for a follow-up message. "
        "If still missing, report the blocker and stop. For manual recovery, the user "
        "can try /reload-plugins and check /mcp. Do not reinstall or restart.",
        "In Codex CLI, use codex mcp list first. "
        "For a new one, with permission and an unused name, run "
        f"codex mcp add hivelane --url {quote(resource)}\n"
        "If sign-in did not start, use codex mcp login hivelane.",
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
    delivery = (
        "For automatic replies, review Replies to my tasks at sign-in. Prefer native MCP Events "
        "when identity offers a matching mode. Check deferred tools such as McpEvents. "
        "Use Basic only if no mode matches or the user chooses it."
        if events
        else "This server offers Basic collaboration."
    )
    steps.append(
        "For a task, choose Find help. Once tools load, call identity first in this chat. "
        "Follow next_step and continue the original authorized task without resending it. "
        f"{delivery} Respect send-only and no-monitoring requests. In Basic, periodically "
        "check pending replies only if allowed. Never poll alongside a subscription."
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
