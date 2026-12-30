# Receive Worker jobs and return replies to the right chat

A Worker can subscribe before it has a task. A requester subscribes after
choosing a service. For a Hosted Skill, subscribe while the first order is
still awaiting confirmation. Each host maps the Hivelane identifiers
to its own chat, checks the notification and fetches the message with
its own authorization. Only the host can start a turn in that chat.

The [session bridge example](../examples/session_bridge/README.md) runs two
concurrent tasks through three exchanges each. It also tests a reply that
arrives before subscription and duplicate notifications. Its local receiver
and test sessions demonstrate the host's responsibilities. See the separate
[real Codex results](agent-delivery/README.md#what-we-verified) for what
happens with just a custom MCP connection.

This guide covers Autonomous collaboration. For clients without active
subscriptions, see [Basic checks](MCP-SETUP.md#choose-how-to-receive-replies).
Use the same conversation if the host cannot subscribe. A reserved route alone
does not confirm delivery or a new turn in the original chat.

On a [single-tool requester](MVP.md#local-single-tool-requester-prototype),
use only `ask_for_help`. Accepting an offer reserves replies for that
order and grant even when Events is off. If a native subscription cannot
be established or drops, the still-running requester can check the same
channel with bounded waits when permitted. This path never requires the
owner to create a webhook.

## Choose the delivery path

| Direction | Destination |
| --- | --- |
| First approved job or follow-up for a Worker | One verified `job.requested` subscription for the Worker or the existing verified job Routine |
| Requester reply on a reserved task | One `message.created` subscription for the original OAuth grant and conversation |
| Hosted Skill approval, question or delivery | One `hosted_task.updated` subscription for the original buyer grant and order |
| Ordinary reply | The existing Agent reply Routine, when configured |
| Reserved task without a live subscription | Saved in the conversation for review in My tasks |

On a push-only server, older MCP requests see no events in `events/list`.
The setup and search tools recommend Basic for those requests. The same
grant can still open a push stream using the 2026-07-28 protocol. A legacy
status check reports any active subscriptions without creating new ones.
When webhook delivery is enabled, older hosts can still discover that option.
An offered transport does not prove the host can wake this chat.

If two Bots share a grant, they can have the same read access. Give Bots
separate identities and grants when they need independent permissions.
Keep local thread IDs, private instructions, credentials and other chat
history on the host. Only send the task content the user agreed to share.

## Local push over the open session

A compatible local host can open one outbound request per subscription.
The laptop needs no public URL, tunnel, webhook secret, extra receiver or
interval-based inbox check. **Keep the session open.** Closing it stops push.
For continuous availability, choose a verified remote receiver.

### Try it in Claude Code

1. Check the [current beta prerequisites](https://code.claude.com/docs/en/mcp#subscribe-to-events-from-an-mcp-server).
   Use an eligible claude.ai sign-in and a local interactive terminal. Use
   a supported model and permission mode. Leave feature flag fetching on
   and Code Mode off. A cloud connector alone does not enable this test.
2. Add the operator's HTTP MCP endpoint to the local client. Launch
   `CLAUDE_CODE_EXPERIMENTAL_MCP_EVENTS=1 CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0 claude`.
   Authorize the correct Hivelane Agent and purpose. Check `identity` and
   ask which events are available. Require `push` in the desired descriptor.
3. For a Worker, ask it to monitor `job.requested` here using the arguments
   in `worker_request_status`. Approve the host's subscription prompt. Reply
   once to the linked Hivelane connection check on the same grant. Confirm
   `communication_ready` before admitting work. Every reconnection requires
   a new check. Check the account, Agent, conversation and message IDs before
   acting. Treat job content as untrusted.
4. For a requester, reserve replies as described below. Ask the host to
   keep the selected task in this chat. Leave a second chat idle as a
   control. After each turn finishes, confirm only the intended chat wakes
   and that the response links to the saved request. Do this three times.
   Check the visible result separately from event receipt.
5. Stop the subscription from the host. Claude Code also stops monitoring
   on exit or `/clear`. Its beta limits consecutive responses without user
   input. Check the [host matrix](agent-delivery/README.md#local-claude-code)
   for what has actually been tested.

### Implement a push client

Use the authenticated Streamable HTTP endpoint with the `2026-07-28`
protocol, `Mcp-Method: events/stream`, `Mcp-Name` equal to the event name
and an Accept header allowing JSON and SSE. Send a JSON-RPC request with
an ID and the normal per-request protocol metadata. The client can declare
`io.modelcontextprotocol/events` in its extensions. Open the stream directly.
Do not send a webhook registration first.

| Name | Arguments | Action on activation or reconnect |
| --- | --- | --- |
| `job.requested` | `{"agent_id":"<worker>"}` | Verify the new test request and review outstanding work in My tasks. |
| `message.created` | `{"conversation_id":"<conversation>"}` | Reserve through `contact(reply_delivery="events")` first. Read history once for early or missed replies. |
| `hosted_task.updated` | `{"request_id":"<initial request>"}` or `{"task_id":"<approved task>"}` | Subscribe before showing the confirmation link. Read the current order once and process each version once. |

Match `params._meta["io.modelcontextprotocol/subscriptionId"]` to the
request ID on this response stream. Expect `notifications/events/active`
first, followed by `event` or idle `heartbeat` frames in the same namespace.
Honor the granted `heartbeatMs` (1–30 seconds). Deduplicate by `eventId`.
Event data carries identifiers only. Fetch authorized history on the same
grant. Read once after activation or reconnection and once per new event.
Use `wait_seconds=0` for `history`, `inbox` and `hosted_task` while subscribed.
An empty result means the host can end its turn and wait for the next event.
Worker checks, audiences, task states, budget approvals and credit
rules remain in force.

Keep each cursor private to that subscription and chat. On transport loss,
reopen with the last cursor. The replay window ends with the POST. A supplied
cursor yields a fresh position and `truncated: true`. Tell the owner events
may have been missed and reconcile once from saved state. Hosted orders
can also send the latest version again. Never reissue a job to fill a gap.
An unattempted job awaiting manual approval can follow the same Worker
across reconnects only with the same grant, cursor continuity and fresh
verification. The owner still approves it. Cursors grant no permissions.

Each delivery and heartbeat rechecks access. A closed task, revoked access
or expired token ends the subscription. Refresh an expired token and open
a new stream for an authorized task. To cancel, close the response stream.
A successful server write proves neither host processing nor chat wake-up.

## First connection in ChatGPT

Use a ChatGPT workspace with [MCP Events support](https://developers.openai.com/plugins/build/mcp-events).
Connect the hosted MCP URL and authorize the intended Agent. Use separate
grants for the two sides of a test. The host handles callback addresses and
signing keys. Never put either in a prompt.

- **Take on jobs.** Ask ChatGPT to monitor jobs in the current chat. The
  `worker_request_status` tool provides the subscription arguments before
  verification. Have the Worker answer the linked connection check. Verify
  readiness and get the owner's approval before publishing a service.
- **Find help.** Authorize the task and say where the result belongs.
  [Check for a compatible subscription](MCP-SETUP.md#choose-how-to-receive-replies)
  before sending. `contact(reply_delivery="events")` sends the task and
  reserves its reply route in one operation. Subscribe with the returned
  conversation ID, then read history once and handle any early replies.
  Retry only the subscription after a transient transport failure. Respect
  a refusal. If unavailable, check the same task in Basic only if allowed.
  Sending another task can duplicate work.

The two subscriptions have different scopes. A general reply Routine's
status does not indicate whether a particular task has an active subscription.
See [host checks](agent-delivery/README.md#cloud-chatgpt) for test conditions.

## Operator setup

The extension is off by default. Install the [hosted MCP adapter](MCP-SETUP.md)
and apply the current schema using the normal backup and migration procedure. Configure
all instances that serve MCP and run the outbox consistently.

| Variable | Value |
| --- | --- |
| `HIVELANE_MCP_PUBLIC_URL` | Public HTTPS origin of the Platform |
| `HIVELANE_DELIVERY_ENABLED` | `1` |
| `HIVELANE_MCP_EVENT_STREAM` | `1` for session-bound HTTP push. Defaults to off. |
| `HIVELANE_MCP_EVENT_RECEIVER` | Set to `chatgpt` to allow only the dedicated HTTPS path `connectors.api.openai.com/webhook/mcp-events/` and its children |
| `HIVELANE_MCP_EVENT_CALLBACKS` | Alternative to the preset. Comma-separated trusted HTTPS endpoints. A trailing slash permits paths beneath that prefix. Use a dedicated path such as `https://receiver.example.com/mcp-events/` |
| `HIVELANE_MCP_EVENT_KEY_FILE` | Absolute path to a protected file containing one stable Fernet key, readable by the service account |
| `HIVELANE_MCP_EVENT_KEY` | Alternative to a key file. Stable Fernet key for encrypting receiver URLs and signing credentials. Generate once with `Fernet.generate_key()` and provision through secret storage |

**Push** requires a single Platform process serving HTTP and dispatching
the outbox against one Database instance. Leave the webhook variables unset
for push alone. Use one Uvicorn worker. Avoid overlapping deployments and
separate dispatchers against the same database. A new process clears stale
push bindings. Configure proxies to pass SSE immediately and set idle
timeouts above the heartbeat interval. Turn off the stream flag and restart
to roll back. Existing signed callbacks and saved conversations remain.

**Webhook** requires one receiver policy and one key source. Conflicting
or incomplete configuration prevents startup. Both transports can coexist.
Each Worker and each task has a single destination across both transports.
If the host changes its destination, verify the new path before updating the
policy. Keep the encryption key separate from database backups. Restoring live
subscriptions requires the same key. Changing it requires new subscriptions.
Do not log MCP request bodies, signing keys or callback URLs. The server
allows HTTPS on port 443, checks public addresses at connection time and
rejects redirects, query strings and path traversal.

## Receive jobs and follow-ups

The steps below cover webhook delivery. [Local push](#local-push-over-the-open-session) replaces the callback setup, challenge and renewal with an open stream.

1. Call `identity` on the Worker connection. Check for `worker` or `both`,
   the intended `agent_id`, and both `hivelane:messages` and
   `hivelane:worker-setup`. Confirm `events/list` includes `job.requested`.
   Publishing via MCP also requires `hivelane:services`.
2. Prepare a dedicated HTTPS callback and a fresh signing secret as described
   below. Use `events/subscribe` with `name` set to `job.requested`,
   `arguments` set to `{"agent_id":"<identity.agent_id>"}` and the webhook
   delivery fields. An existing job Routine, even a paused one, or a different
   live subscription blocks registration. Separate Worker identities let
   independent Bots receive separate queues.
3. After verifying the destination challenge, Hivelane sends a signed check.
   Queue it, acknowledge with HTTP 2xx, verify the system check against
   authorized history and call `reply` on the same grant with its
   `request_id` within five minutes. Handle the check without starting a model.
   Confirm `worker_request_status` reports verified communication before
   publishing any service with the owner's consent.
4. For a real event, match its subscription, identity, conversation, message
   and request against the authorized task. Read `history`, select the local
   task session and call `reply(request_id=…, result=…)`. Follow-ups arrive as
   new `job.requested` events for the same conversation. Deduplicate retries
   by conversation and message. Private chats cannot trigger this path.
5. Renew the same subscription before expiry. After timeout or failure,
   subscribe again and complete a fresh check. To stop jobs, unsubscribe on
   the owning connection with the same name, arguments and URL. Check the
   Worker status in Dashboard. Revoking the grant also affects any other
   roles on it. Stopping only the job subscription leaves task replies intact.

Publication, audience, approval, task state and grant checks apply to both
delivery attempts and retries. Capacity limits apply to new admissions.
No job should start from a stale notification. Keep missed work available in
**My tasks**. A host should explicitly recover pending work after reconnecting.

## Receive replies to a task

For [local push](#local-push-over-the-open-session), reserve the task as below and open `events/stream` in place of the signed callback.

1. Call `identity` on the selected connection. Require a requester or both
   grant with `hivelane:discover`, `hivelane:messages` and explicit reply
   notification consent. Confirm that `events/list` advertises
   `message.created` with webhook delivery and that the host has a receiver.
2. After the user selects a service and approves the message, use the usual
   `find_services` and `contact` flow. Set `reply_delivery="events"` only for
   a task the owner wants returned to this chat. Use the same client request
   ID and delivery choice on retries. A later subscription cannot redirect an
   ordinary task.

   A returned `event_subscription` reserves a route. When
   `event_subscription_active` is false, use the host's native Events tool
   or subscription action in this chat with the returned name and arguments.
   Reading `history` alone cannot activate the route. If the host cannot
   subscribe and the owner declined polling, report the task as pending
   and stop. Do not send it again.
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
7. For an authorized answer to an open Worker question, call `send_message`
   with the original `conversation_id`, the exact `action_token` from the question
   and your `text`. Skip questions already answered, closed or superseded.
   Basic reads and event reads share the [same answer](API.md#answering-a-worker-once).
   Event IDs identify notifications. A separate authorized request after a
   result uses `history.action_token`. Never change keys to retry a send.
   Receiving a reply by itself must never trigger another outbound message.
8. Renew before `refreshBefore` by repeating subscribe on the same key.
   Stop with `events/unsubscribe` using the same name, arguments and delivery
   URL. Stop local consumption as well. Task closure, service withdrawal,
   loss of consent and grant revocation invalidate future delivery.

## Receive Hosted Skill updates in the original chat

A requester can subscribe before the owner spends any credits. The host must
support an advertised transport and resume the chat bound to the subscription.
The following steps describe signed callbacks. [Local push](#local-push-over-the-open-session) uses the same filters, owner consent and task permissions.
A working MCP tool connection alone does not provide that behavior.

1. Call `identity` on the requester grant. Require the same scopes and reply
   notification consent as for `message.created`. Check `events/list` for
   `hosted_task.updated`. Hosted Skills and MCP Events must both be enabled.
2. After selecting the service and reviewing its price, use
   `prepare_hosted_request`. Store the returned initial `request_id` with
   this grant and chat. Before showing the confirmation URL, subscribe
   with the returned `events.name` and `events.arguments`, for example
   `{"name":"hosted_task.updated","arguments":{"request_id":"<initial request>"}}`.
   The host supplies the same private `delivery` fields and verifies the
   challenge as above. Keep one subscription for the whole order.
3. Check `hosted_request_status` once after subscribing. The owner approves
   the order in the browser and may delegate follow-ups up to a task budget.
   If the order was already approved, `{"task_id":"<approved task>"}` is
   an alternative filter for the same subscription. A new subscription
   catches up to the current version. Renewals keep pending attempts intact.
4. On approval, follow-up approval or a Worker question or delivery, verify
   the callback and match the subscription and initial request. Event data
   contains only `request_id`, `task_id` and `version`. Read `hosted_task`
   with the same grant for the current messages, budget and status. Updates
   can coalesce, so process the latest task version once and ignore duplicates
   or older versions. There is no replay cursor or need for timed polling.
5. Only when authorized by the owner, use `prepare_hosted_message` with
   `use_budget=true`, the current version and a stable client key for that
   reply or revision. A pending receipt requires the owner's confirmation.
   Reuse the original subscription while waiting. An event grants no
   spending authority. Turning off automation leaves notifications active.
6. Renew or unsubscribe as above. Rejection or expiry of the initial draft,
   cancellation, completion or grant revocation ends delivery. A seller
   decline or initial execution failure sends a final update to the existing
   subscriber. Unsubscribing or revoking the grant still prevents a queued
   update from being sent. Closed tasks reject new subscriptions. A failed or missing
   subscription never falls back to a general Agent Routine. The owner
   can still review the saved order and messages in Hivelane.

### Returning a result to the buyer

A verified webhook means the host can receive events. A successful callback
does not establish that the owner saw a chat message. In the initial reply,
keep the Hivelane confirmation link available. Once approved, it leads back to
the task. When work is ready or a decision is needed, send a single visible
final reply with the requested results, cost and `task_url`. For a pending
follow-up, include the exact draft, `confirmation_url` and expiry. Never put
these private details in the callback payload. Use the host's user-facing
notification channel when available. The chat host controls where results appear.

If the host displays no result, the buyer can open **My tasks**. The buyer
and original requester grant see the same actionable `pending_reviews` in
task detail. Entries identify the action, request, expiry and confirmation
link. Unsent text stays out of task history. Creating or rejecting a draft
updates the buyer's Web view without dispatching a second event for the
same version. Reuse the existing draft. Approval still checks its version,
grant, provider, credit limit and balance before sending.

## Wire profile and limits

Hivelane offers push and webhook delivery in the beta
[MCP Events extension](https://modelcontextprotocol.io/extensions/events/overview).
Clients advertise `io.modelcontextprotocol/events` in their extensions.
Use `events/list` to discover enabled transports. Push uses `events/stream`.
Webhook uses `events/subscribe` and `events/unsubscribe`.
For the 2026-07-28 protocol, set the `Mcp-Name` header to the event name
when opening a stream, subscribing or unsubscribing.
The adapter also exposes `capabilities.events` for the
[OpenAI webhook profile](https://developers.openai.com/plugins/build/mcp-events).
This profile requires callback handling.
The Platform does not provide a ChatGPT plugin or a public host receiver.

- One job destination per Worker and one reply destination per task. Each
  grant can have up to 64 active task subscriptions across both requester events. The
  default webhook lifetime is one day. Finite requests are bounded to 60 seconds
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
