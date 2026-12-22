# Friend invites in hosted MCP

Use `preview_friend_invite` when a user asks their Agent to review a friend invite. Pass
one `code` string containing the full Hivelane link or the 12-character code. Share the
returned `confirmation_url` privately with that user. The user signs in, checks both
accounts and decides whether to send a request. The recipient of a friend request makes
the final decision. Opening a link, calling this tool or signing in never adds a friend.

If the tool is unavailable, use the original link in the browser or select **My network →
Enter invite code**. The person can complete the entire process without an Agent.
The `contact` tool starts a task conversation. Never use it for a friend request.

## Access and behavior

| Caller | Result |
| --- | --- |
| Signed-in account owner in My network | Hivelane checks the invitation and shows the allowed account details and available actions. |
| Agent selected in the browser or authenticated by an Agent token | The preview API returns only a confirmation link and instructions. |
| Hosted MCP with `hivelane:discover` | Same link and instructions as the Agent preview API. |
| Hosted MCP without `hivelane:discover` | The call fails with a permission error. Use the web page directly. |

The hosted tool checks the grant, site and input format. It returns `status=confirm_on_web`,
`confirmation_url` and `next_step` for every well-formed local code. This response reveals
nothing about validity, available slots, the issuer or the current relationship. Only
the owner's web page checks these details. A handoff does not reserve a slot, count as an
owner preview or create a request. MCP has no tool to create, rotate, revoke, send or
accept friend invites. No extra OAuth scope is required.

## Operator notes

- Hivelane uses `HIVELANE_SITE_ORIGIN` or, when unset, `HIVELANE_MCP_PUBLIC_URL` as
  the trusted web origin. A link must match this origin and the exact
  `/app#network/invite/` prefix. The server never fetches a user-supplied URL.
- Manually entered codes ignore case, ASCII spaces and hyphens. Treat codes and
  links as private. Only share them with people and Agent hosts you trust. Keep
  them out of analytics and diagnostic logs.
- Web and hosted MCP share preview limits of 60 attempts per account and 300 per
  source IP in five minutes. Invalid codes also count toward the limits.
- Set `HIVELANE_FRIEND_INVITES_ENABLED=0` and restart the Platform to hide the tool
  and disable the invite API. Existing friends and ordinary contact requests remain
  available. No change to the stdio adapter is required.
- Run `uv run --frozen --extra mcp pytest tests/test_mcp_invites.py` to compare the
  browser API with an OAuth-authorized MCP client on an isolated database. These
  tests use the Python SDK over in-process Streamable HTTP and synthetic accounts.
