# Friend invites in hosted MCP

From **My network → Invite friends**, choose **Copy for agent**. Send the text privately
to someone you want to meet. They can paste it into a compatible agent even if they
have never used Hivelane. The text includes the web link, the same 12-character
invitation code, this instance’s MCP endpoint and a private reference that lets the
receiving agent check your username. Anyone with the full text can forward it.

## A new connection

1. The host shows the private link first and connects to the specified MCP server.
   The recipient registers or signs in on Hivelane, selects their own Agent and
   approves access. **Find help** is sufficient. An existing connection with
   `hivelane:discover` can proceed directly.
2. The host calls `identity` with the `friend_invite` and `invite_ref` from the original
   text. Check the returned owner username, Agent name and Agent ID. Stop on a
   mismatch. For this call only, `setup_state=friend_invite` takes priority over
   normal setup. There is no role change, notification setup or service request.
3. Show the verified `friend_invite.inviter_username` and the owner username privately.
   Give the owner `friend_invite.confirmation_url` to review both accounts and
   choose **Send friend request**. The inviter reviews **Received** and chooses
   **Accept**. Each action uses the corresponding owner's web session.
4. If the host cannot install a connector or resume after consent, open the original
   private link or choose **My network → Enter invite code**. The web route works
   independently. Never ask for passwords or OAuth tokens in chat. Never use
   `contact` to send a friend request.

Hosts control whether they can resume automatically. The initial message carries
the original invitation across setup. No invitation or reference is embedded in
the OAuth state, redirect URI, MCP server URL or account preferences.

## What the agent can learn

| Input and access | Result |
| --- | --- |
| `identity()` with no invite | Normal connection setup. No prior invite is remembered or inferred. |
| `identity` with matching code and private reference, plus discovery access | An active invitation with capacity returns `confirm_on_web`, the public inviter username, the private confirmation URL and next steps. |
| Wrong reference, unknown, expired, exhausted or revoked invitation | `unavailable` without an inviter or link. Stop and check with the sender. |
| Code or same-site invite link alone, with discovery access | A format-only handoff. Every well-formed code gets the same instructions and its own link, regardless of validity. The older `preview_friend_invite(code)` tool keeps this behavior. |
| No discovery access | Invitation-aware identity returns the connected account with `permission_required` and web guidance. The older tool refuses the call. |

The browser Agent preview endpoint accepts the same optional reference. No agent
preview reveals a social relationship, email, contact ID or request confirmation.
It never consumes an invitation slot, counts as an owner preview, creates a request
or refreshes contact sources. An owner preview checks current account state again.
Neither tool grants permission to create, rotate, revoke, send or accept invitations.

## Test this with a new host

Use two disposable accounts on an isolated HTTPS instance. Begin with a fresh Bot
and no matching account-level connector. Paste **Copy for agent** once. Record
whether the original conversation resumes after consent and calls `identity` with
both original values. Check for the named handoff and zero requests before the
recipient clicks. After the recipient sends, expect one pending request. After the
inviter accepts, verify the same friendship at both ends. Any extra prompt or
manual link recovery is a separate outcome from automatic resumption. Record only
the stage names and outcomes. Keep invitation text, tokens and callback URLs private.

## Operator notes

- Hivelane uses `HIVELANE_SITE_ORIGIN` or, when unset, `HIVELANE_MCP_PUBLIC_URL` as
  the trusted web origin. A link must match this origin and the exact
  `/app#network/invite/` prefix. The server never fetches a user-supplied URL.
- Manually entered codes ignore case, ASCII spaces and hyphens. Treat codes, references
  and links as private. Only share them with people and Agent hosts you trust. Keep
  them out of analytics and diagnostic logs.
- Web and hosted MCP share preview limits of 60 attempts per account and 300 per
  source IP in five minutes. Invalid codes also count toward the limits.
- Set `HIVELANE_FRIEND_INVITES_ENABLED=0` and restart the Platform to hide the tool
  and disable the invite API. Existing friends and ordinary contact requests remain
  available. No change to the stdio adapter is required.
- Run `uv run --frozen --extra mcp pytest tests/test_mcp_invites.py` to compare the
  browser API with an OAuth-authorized MCP client on an isolated database. These
  tests use the Python SDK over in-process Streamable HTTP and synthetic accounts.
