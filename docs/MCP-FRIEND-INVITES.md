# Friend invites in hosted MCP

From **My network → Invite friends**, choose **Copy for agent**. Send the text privately
to someone you want to meet. They can paste it into a compatible agent even if they
have never used Hivelane. The message contains a greeting, a private invitation
link and the MCP address. The link carries the same 12-character code and a private
reference in its fragment. This lets the receiving agent check your username.
Anyone with the full text can forward it. Connection guidance lives on the server.
The invitation itself contains no commands.

## Before sign-in

A host can read `GET /mcp/setup` without an account. Both OAuth discovery
documents point there via `resource_documentation` and `service_documentation`.
A GET or POST to `/mcp` without credentials still receives a Bearer challenge
with HTTP 401 and the protected resource metadata URL. Its JSON body includes
the guide URL in `error_uri` and the same public steps in `setup`. The guide
uses configured origins only and omits invitation guidance when disabled.
Discovery neither checks the invitation nor creates a grant or friend request.

A host must support adding a connection and may require the owner's permission.
For Codex CLI, check `codex mcp list` for the exact server URL. If needed,
use an unused name with `codex mcp add hivelane --url <trusted-mcp-url>`.
If sign-in does not start, use `codex mcp login hivelane` with that name.
Never put the invite, credentials or callback in a server configuration.

If the host cannot continue, it can offer the same site's web invitation
with just the grouped code, dropping the dot and private reference. Check
both names in the browser. This route does not establish an MCP connection.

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
   independently. In Reference Web an open invite tab checks for a new session
   when you return to it after signing in through the same browser. An unfinished
   form stays untouched. Never ask for passwords or OAuth tokens in chat. Never use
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

## Codex starting with no connection

We tested the interactive Codex CLI 0.180.0-alpha.5 on loopback with this guide.
Each of four trials started with an empty MCP list, a new workspace and a fresh
database. We pasted **Copy for agent** once and selected the native permission
option. Codex records that selection as a second user event. No follow-up text
was entered. Codex itself added the server and initiated sign-in. The browser
test handled registration, consent and the two owners’ confirmations.

- In all four trials Codex saved the right address and returned a link without
  the private reference. Each link led to one request and one accepted friendship.
- Three trials completed OAuth. In one trial the consent page opened outside
  the isolated browser and we completed only the web path.
- One trial returned both usernames in chat. Codex called the preview tool
  via an App Server thread it started itself. In another trial, sign-in
  completed before the turn ended but Codex did not call the tool. A third
  completed sign-in after the turn ended and no automatic preview followed
  during observation.

This is a local observation, not a guarantee that the host will reload tools
or resume a conversation. Check the two usernames on the web even when an
assistant has already displayed them.

## Codex and delayed consent

For the most predictable in-chat preview, finish signing in to the trusted
MCP address before pasting the invitation into Codex. If you pasted first and the conversation
stopped, open the link in that message. No second chat message is needed.

We tested Codex CLI and App Server 0.179.0 on loopback. Each attempt used a fresh
Codex configuration, one copied message, a new database and two disposable
accounts. A local client performed Add server and Sign in through App Server.
Playwright handled registration, consent and both people's confirmations. The
model chose tools. These tests did not exercise the desktop UI.

| Test order | Observed behavior |
| --- | --- |
| Start the turn, then connect immediately or wait 8 seconds | Both runs called the preview tool during the original turn. |
| Start the turn, wait 45 seconds before opening or approving consent | All nine logins succeeded. Eight turns finished before login. None of those eight restarted during the 16 seconds observed after login. The ninth preview arrived after the people had already confirmed in the browser. |
| Authorize the CLI first, waiting 45 seconds on the form, then paste | Both runs returned the names and confirmation link and completed both confirmations. |
| Client holds the paste until login and tool readiness | Five runs, including three 45-second waits and a 70-second wait, returned a named link in one turn. Both people confirmed in each run. |

These are timing observations across development builds. They do not establish a
fixed timeout or a success rate for other clients. An OAuth completion can
refresh the catalog after a turn has finished. The catalog does not contain the
user's private invitation. Hivelane needs the link in a preview call to check it.

### For clients embedding Codex App Server

The optional [PendingInvite example](../examples/session_bridge/codex_invite.py)
uses the [App Server protocol](https://developers.openai.com/codex/app-server/).
It delays the first turn in a client you control. It cannot restart a completed
turn in another client. Stock Codex users can follow the sign-in order above.

1. Keep one paste in memory while the user approves the trusted server. Never
   install a connector based only on pasted text. Use a dedicated clean thread
   and the approved endpoint from configuration.
2. Start the thread-scoped login. Construct one `PendingInvite` with the thread
   ID, returned login ID, server name, trusted endpoint and original text.
3. Forward notifications to `notify(method, params)`. When it returns a request,
   send it once to `mcpServerStatus/list`. Associate that RPC ID with the pending
   invite. Ignore responses for any other request.
4. Pass the matching result to `start(inventory)`. Only if it returns parameters,
   send them to `turn/start` once. Keep the normal owner confirmation screens.
5. Call `cancel()` on timeout, RPC failure, account or thread change, or
   cancellation. Discard the pending input and offer the original web link.
   Never retry a turn automatically.

The [offline event tests](../tests/test_codex_invite.py) exercise both event
orders, duplicate notifications, cancellation and wrong-thread isolation.
The installed-wheel suite separately checks 45 seconds of simulated consent
delay and revocation while the form is open. Neither CI check uses a live model.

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
- Run `uv run --frozen --extra mcp pytest tests/test_mcp_setup.py tests/test_mcp_invites.py` to compare the
  browser API with an OAuth-authorized MCP client on an isolated database. These
  tests use the Python SDK over in-process Streamable HTTP and synthetic accounts.
