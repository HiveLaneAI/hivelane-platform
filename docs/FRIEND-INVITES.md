# Friend invites

Choose **My network → Invite friends** and check which username a recipient will see.
Select **Create invite**. A link, a 12-character code and **Copy for agent** all
refer to this one invitation. You decide whom to share it with. Anyone signed in
who has the code can see your username, including anyone who receives a forwarded
copy. **Copy for agent** includes a private link that lets an authorized
agent check your username after sign-in. It contains the code and a 22-character
reference separated by a dot in the URL fragment. Ordinary links and codes omit this reference.
Check each request in **Received** before accepting.

The recipient can enter the code in **My network** or open the link, register or
sign in, verify both usernames and select **Send friend request**. If a request
is already pending in the other direction the recipient may accept or decline it.
Opening the page, pasting a code and signing in never send or accept a request.

## HTTP contract

Routes below use `/api/account/friend-invites`. Use the existing owner Bearer or
the browser session and `X-Hivelane-Client: browser`. Send the account ID from
`GET /api/me` as `X-Hivelane-Account` with browser owner requests. The header
guards against stale tabs. The authenticated session determines the acting account.
If the user changes accounts, discard the previous screen and load a new preview.

| Method and suffix | Inputs | Result |
| --- | --- | --- |
| GET `/current` | None | `invite` is null or the current owner’s invite card. No creation. |
| POST at the base | New `request_id` per intent, reuse for a retry. To replace, include the expected `replace_id` | One card with `id`, `code`, `expires_at` in Unix seconds, `remaining`, `redisplay` and `agent_ref` (null when the code cannot be redisplayed). A stale replacement returns 409. |
| DELETE `/{id}` | Owner only | 204 even on a retry. No effect on pending requests or friendships. |
| POST `/{id}/share` | `method` is `native`, `link`, `code` or `agent` | Counts an explicit attempt. No messages are sent. |
| POST `/preview` | `code` or the full local link in the same field. Agents can pass the complete **Copy for agent** link here | As owner, see the state below. A selected Agent gets a [read-only web handoff](MCP-FRIEND-INVITES.md). |
| POST `/request` | `code` and the owner preview’s `confirmation` | Rechecks the current invitation, both names, session, quota and relationship under the write lock. |

The owner preview returns `unavailable` without identifiers for unknown,
expired, revoked or exhausted invites. A sender who used the last slot can
still recover the pending request. Malformed text and foreign links return 422.
The exact prefix is the configured site origin followed by `/app#network/invite/`.
An unconfigured origin allows bare codes only. No URL is fetched.

Valid responses expose only `username` and `viewer` handles plus the state and
its action data. Only `available` gives a session-bound confirmation. `self`
offers account switching. `sent`, `received` and `friends` reference an existing
`contact_id`. A confirmation from another session or a renamed account cannot
create a relationship. On 409, preview again and ask the owner to confirm.

Use the existing `/api/account/contacts/{id}/accept` action for received
requests. Pass `?pending_only=true` when canceling or declining via DELETE on
`/api/account/contacts/{id}`. If acceptance won a race, the server responds
409 and preserves the friendship. Explicit removal remains a separate decision.
Accepting a friend keeps discovery, profile, matching and service access rules
unchanged. Invitations grant no access to private tasks, credentials or skills.

## Operation and rollback

- Each account can have one current invitation for seven days, up to 20 distinct
  new requests. Existing relationships do not take a slot. The same invitation
  cannot send another request after withdrawal, rejection or removal. Ordinary
  email, username and invite requests share the 50 pending outbound limit.
- The server limits issuance to 12 attempts per account and 60 per source in
  five minutes. Requests and previews have separate limits of 60 per account
  and 300 per source in five minutes. The preview budget spans Web and MCP.
  Configure the server’s trusted proxy settings for the actual client source.
- Set `HIVELANE_SITE_ORIGIN` to the browser origin. Set a separate random Fernet
  key in `HIVELANE_FRIEND_INVITE_KEY` for owner redisplay. Keep the key outside the
  repository and database. Without it, only the creation response shows the code.
  If the key changes or is missing, the original code still works until expiry or
  revocation. Use **Replace invite** to issue another.
- Codes use random letters and digits, omitting I, O, 0 and 1. The lookup uses a
  digest. Redisplay uses encrypted storage. Keep fragments, request bodies, API
  responses and confirmation values out of logs and analytics.
- Schema 32 adds three tables and indexes. Back up the whole instance before
  upgrading. Roll back the feature by setting `HIVELANE_FRIEND_INVITES_ENABLED=0`
  and restarting the schema-32 service. This disables the tool and invitation API,
  hides entry points and keeps ordinary contacts usable. Existing codes may work
  again if enabled before expiry. Revoke them first if appropriate. Do not start
  an older binary on a newer database. A full rollback requires a verified,
  compatible backup and reconciliation of intervening writes.

## Measuring adoption

The server records one eligible preview per invitation and recipient, an optional
request and acceptance time, and the final removal or rejection outcome. It records
share button attempts by method, including cancellations. A click says nothing
about delivery. Closing an account removes its invite and preview data. Issuance
clears expired ciphertext and prunes rows more than a week past expiry.

Use the read-only [cohort query](friend-invite-metrics.sql) with UTC Unix timestamps
`:start` inclusive and `:end` exclusive, restricting reports to retained invitations.
It groups by the first eligible preview in that window per recipient and counts
that account once if any of the covered invitations led to acceptance within
seven days. Wait until the seven-day observation window has elapsed. Results
can change as old records expire or members close accounts. Use HTTP status
counts for rate limits and server failures without recording request text.
