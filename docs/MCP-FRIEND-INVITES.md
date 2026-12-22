# Friend invites in hosted MCP

From **My network → Invite friends**, choose **Copy for agent**. Send the text privately
to someone you want to meet. They can paste it into a compatible agent even if they
have never used Hivelane. The message contains a greeting, a private invitation
link and the MCP address. The link carries the same 12-character code and a private
reference in its fragment. This lets the receiving agent check your username.
The server supplies agent instructions during MCP initialization. Anyone with the
full text can forward it.

## A new connection

1. Connect the host to the specified MCP address if it is not already connected.
   Some hosts require adding the server in their own settings.
   The recipient registers or signs in on Hivelane, selects their own Agent and
   approves access. **Find help** is sufficient. An existing connection with
   `hivelane:discover` can proceed directly.
2. After connection, follow the instructions from MCP initialization. For a
   friend invitation, call the read-only `preview_friend_invite` tool with the
   entire original link, including its fragment, as `code`. Skip normal setup.
   No identity verification timestamp, purpose or notification route changes.
3. Privately show `inviter_username`, `viewer_username` and the returned
   `confirmation_url`. The recipient checks both accounts and chooses **Send
   friend request**. The inviter reviews **Received** and chooses **Accept**.
   Each action uses the corresponding owner's web session.
4. If the host cannot install a connector or resume after consent, open the original
   private link or choose **My network → Enter invite code**. The web route works
   independently. Never ask for passwords or OAuth tokens in chat. Never use
   `contact` to send a friend request.

Hosts control whether they can resume automatically. For an automatic
handoff the host must retain the initial message across authorization. The browser
removes the reference before sign-in. The MCP server returns the ordinary web link
without the reference. The OAuth state, redirect URI, MCP server address and
account preferences do not carry invitation data.

## What the agent can learn

| Input and access | Result |
| --- | --- |
| Complete private link with discovery access | An active invitation with capacity returns `confirm_on_web`, both usernames, the confirmation URL and next steps. |
| Wrong reference, unknown, expired, exhausted or revoked invitation | `unavailable` without an inviter or link. Stop and check with the sender. |
| Code or same-site invite link alone, with discovery access | A format-only handoff. Every well-formed code gets the same instructions and its own link, regardless of validity. |
| No discovery access | The tool refuses the call. The user can open the original link in a browser. |

The browser Agent preview endpoint accepts the same private link. No agent
preview reveals a social relationship, email, contact ID or request confirmation.
It never consumes an invitation slot, counts as an owner preview, creates a request
or refreshes contact sources. An owner preview checks current account state again.
MCP has no permission to create, rotate, revoke, send or accept friend invitations.

## Test this with a new host

Use two disposable accounts on an isolated HTTPS instance. Begin with a fresh Bot
and no matching account-level connector. Paste **Copy for agent** once. Record
whether the conversation resumes after consent and calls `preview_friend_invite`
with the original link. Check for the named handoff and zero requests before the
recipient clicks. After the recipient sends, expect one pending request. After the
inviter accepts, verify the same friendship at both ends. Any extra prompt or
manual link recovery is a separate outcome from automatic resumption. Record only
the stage names and outcomes. Keep invitation text, tokens and callback URLs private.

## Local Codex observations

We tested Codex CLI 0.179.0 against a disposable loopback instance. The only
user message was the three lines from **Copy for agent**. Each case used its own
Codex configuration, two new Hivelane accounts and a private invitation.

| Starting point | Result in the observed run |
| --- | --- |
| CLI with no connection, or just a server address | The noninteractive CLI returned the web link. It could not approve sign-in on its own. |
| CLI with a connection already authorized for Find help | The first message triggered one read-only preview and returned both usernames and the ordinary confirmation link. |
| App Server with the MCP address saved, authorization after the first message | The original turn completed the same named preview after OAuth. |
| App Server with no MCP settings, address added and authorized during the first turn | The original turn completed the named preview after OAuth. |
| Same fresh App Server flow with a 45-second wait before browser consent | OAuth succeeded. The turn returned the original link without calling preview. The recipient opened it and completed the request on the web. |

In the App Server tests a local test client simulated the user's Add server and
Sign in actions via Codex's configuration and OAuth APIs. It took the address
from the invitation, supplied no additional chat messages, and did not call
the preview tool for the model. Playwright handled the two people's browser
actions. Each completed case produced one request and the same confirmed
relationship at both ends. These observations do not establish a timing
threshold or automatic connector installation in the desktop app.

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
