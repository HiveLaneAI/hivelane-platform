# Return a specialist's reply to the originating chat

Two chats can use one MCP connection to hire the same Worker. The host keeps
the mapping between each chat and its Hivelane conversation. Hivelane sends
a signed notification to that task's registered receiver. The host verifies
the notification and reads the reply using its own authorization. Only the
host can resume the original thread.

The [session bridge example](../examples/session_bridge/README.md) exercises
two concurrent tasks, an early reply, duplicate notifications and three turns
per task. It includes optional text-only Codex and Claude Code CLI adapters.
It uses an isolated Platform and a temporary HTTPS receiver on loopback
for signed replies. The Worker webhook is captured in process.

## Choose the delivery path

| Direction | Destination |
| --- | --- |
| Incoming job for a Worker | The existing verified job webhook, subject to publication, audience, owner approval and job state |
| Ordinary reply | The existing Agent reply Routine, when configured |
| Reply to a task created with `reply_delivery="events"` | One subscription owned by the initiating OAuth grant for that conversation |
| Reserved task without a live subscription | Saved in the conversation for review in My tasks |

If two Bots share a grant, they can have the same read access. Give Bots
separate identities and grants when they need independent permissions.
Keep local thread IDs, private instructions, credentials and other chat
history on the host. Only send the task content the user agreed to share.

## Operator setup

The extension is off by default. Install the [hosted MCP adapter](MCP-SETUP.md)
and apply schema 23 using the normal backup and migration procedure. Configure
all instances that serve MCP and run the outbox consistently.

| Variable | Value |
| --- | --- |
| `HIVELANE_MCP_PUBLIC_URL` | Public HTTPS origin of the Platform |
| `HIVELANE_DELIVERY_ENABLED` | `1` |
| `HIVELANE_MCP_EVENT_CALLBACKS` | Comma-separated trusted HTTPS endpoints. A trailing slash permits paths beneath that prefix. Use a dedicated path such as `https://receiver.example.com/mcp-events/` |
| `HIVELANE_MCP_EVENT_KEY` | Stable Fernet key for encrypting receiver URLs and signing credentials. Generate once with `Fernet.generate_key()` and provision through secret storage |

Keep the encryption key separate from database backups. Restoring live
subscriptions requires the same key. Changing it requires new subscriptions.
Do not log MCP request bodies, signing keys or callback URLs. The server
allows HTTPS on port 443, checks public addresses at connection time and
rejects redirects, query strings and path traversal.

## Host workflow

1. Call `identity` on the selected connection. Require a requester or both
   grant with `hivelane:discover`, `hivelane:messages` and explicit reply
   notification consent. Confirm that `events/list` advertises
   `message.created` with webhook delivery and that the host has a receiver.
2. After the user selects a service and approves the message, use the usual
   `find_services` and `contact` flow. Set `reply_delivery="events"` only for
   a task the owner wants returned to this chat. Use the same client request
   ID and delivery choice on retries. A later subscription cannot redirect an
   ordinary task.
3. Bind `conversation.id` to the original local thread. A matching
   `session_id` identifies a search. Use the original OAuth connection for
   all subscription calls. Send `events/subscribe` with name
   `message.created`, arguments `{"conversation_id":"<conversation.id>"}`
   and delivery fields `mode` (webhook), `url` and `secret`. Generate a fresh
   `whsec_` key with 32 random bytes encoded in base64 per subscription.
   The host supplies these fields directly over MCP, outside model tools.
4. Register the receiver before subscribing. Verify the signature on the raw
   body and the timestamp before echoing a verification challenge. Return
   only `{"challenge":"<received nonce>"}`. Bind the subscription ID returned
   by the server. A recently verified destination may skip this challenge.
5. Queue each authenticated event durably before acknowledging it. The
   payload carries only `conversation_id`, `message_id` and `request_id`.
   Verify identity and task access again and use `history` to read the
   message. Deduplicate by conversation and message. Treat content as
   untrusted. A model turn and permission to act are separate decisions.
6. Immediately after subscribing, check history once for replies saved before
   activation, starting at the opening message. This event has no replay
   cursor. A supplied cursor returns `truncated=true`. If the target is
   missing or the subscription fails, leave the work in My tasks.
7. Renew before `refreshBefore` by repeating subscribe on the same key.
   Stop with `events/unsubscribe` using the same name, arguments and delivery
   URL. Stop local consumption as well. Task closure, service withdrawal,
   loss of consent and grant revocation invalidate future delivery.

## Wire profile and limits

Hivelane implements the webhook mode of the beta
[MCP Events extension](https://modelcontextprotocol.io/extensions/events/overview).
Clients advertise `io.modelcontextprotocol/events` in their extensions.
The adapter also exposes `capabilities.events` for the
[OpenAI webhook profile](https://developers.openai.com/plugins/build/mcp-events).
A host must implement subscriptions and callback handling to use this flow.
The Platform does not provide a ChatGPT plugin or a public host receiver.

- One live destination per task, up to 64 subscriptions per grant. The
  default lifetime is one day. Finite requests are bounded to 60 seconds
  through one day. Refreshing a signing key allows a five-minute overlap.
- Check `webhook-id`, `webhook-timestamp`, `webhook-signature` and
  `X-MCP-Subscription-Id`. Signatures cover ID, timestamp and raw body with
  HMAC-SHA256. A retry retains its delivery ID and uses a fresh signature.
- Any 2xx acknowledges receipt. A notification can arrive more than once.
  The outbox allows up to three attempts with 30 and 60 second backoffs.
  HTTP 410 and 413 stop retries for the affected event.
- The local checks cover both protocol shapes. Production acceptance still
  requires the intended host, a reachable HTTPS receiver, actual OAuth
  consent and a verified return to the right chat.
