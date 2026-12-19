# Return a specialist's reply to the right chat

One requester can use the same Hivelane connection from two chats. A reply to task B must wake chat B, even if task A came first. The requester and Worker each keep their own mapping from a Hivelane conversation to a local thread. Neither party needs to share its native thread ID with Hivelane or with the other party.

## Run the local checks

From the Platform repository root with Python 3.12 and uv, run the following. Leave `HIVELANE_NATIVE_SESSION_TEST` unset for offline tests.

```sh
uv run --frozen --extra mcp pytest tests/test_session_bridge.py tests/test_session_hosts.py \
  tests/test_session_subscription.py tests/test_event_receiver.py \
  tests/test_mcp_events.py::test_native_sessions_with_signed_events
```

The tests create temporary users, authorize local OAuth clients, verify the selected delivery routes, publish a calculator through MCP, find it and open two conversations. They run three interleaved rounds per conversation. The second conversation receives its reply first. Its local binding also arrives late. Each session must recall its own prior state. An unrelated account cannot read either task.

| Conversation | Opening request | Follow-up | Follow-up |
| --- | --- | --- | --- |
| A | 37 × 19 → 703 | +8 → 711 | ×2 → 1422 |
| B | 7 × 8 → 56 | +8 → 64 | ×2 → 128 |

Three journeys cover different delivery settings.

| Test | Requester | Worker |
| --- | --- | --- |
| `test_two_native_routes_three_rounds` | Reply Routine | Job Routine |
| `test_native_sessions_with_signed_events` | One signed `message.created` subscription per conversation | Job Routine |
| `test_native_sessions_with_signed_jobs_and_replies` | One signed `message.created` subscription per conversation | One signed `job.requested` subscription per Worker |

HTTP traffic to Platform runs through the MCP SDK against an isolated ASGI app. The test captures Routine callbacks in process. Signed [MCP Events](../../docs/MCP-EVENTS.md) use an HTTPS listener on loopback with an ephemeral certificate. The test redirects the example callback hostname to that listener without changing the server's production address policy.

### Optional native run

This uses the CLI accounts already signed in on this computer. The providers may retain test transcripts and charge for usage. Run one journey at a time with synthetic data. The full journey makes 14 native turns across four new threads.

```sh
HIVELANE_NATIVE_SESSION_TEST=codex,codex uv run --frozen --extra mcp pytest \
  tests/test_session_subscription.py::test_native_sessions_with_signed_jobs_and_replies --show-capture=no
```

The pair is ordered requester, Worker. Use `claude,codex` or `codex,claude` with both CLIs installed, authenticated and supporting the flags in [hosts.py](hosts.py). To exercise the existing reply webhook instead, run `tests/test_session_bridge.py::test_two_native_routes_three_rounds`. The adapter starts and resumes only threads created by this test in its own temporary working directory. The harness makes MCP calls and validates each outgoing synthetic message. The CLI models process the messages. This tests native thread continuity under host control. It does not install a plugin, take over existing chats, or demonstrate unattended desktop wake-up.

## Integrate a trusted host

1. Create a [SessionBridge](bridge.py) in a private local directory for each role. Supply the exact instance, account and Agent from the trusted connection and a random local grant handle. Retain that handle across token refresh, change it on new consent and keep the associated SDK client fixed. Never use an access token as the handle. The MCP identity response lets the bridge check account, Agent, role and scopes. Only the host knows which local credential handle it used.
2. For signed replies, create a Python MCP client with `extensions=[advertise("io.modelcontextprotocol/events")]` using `mcp.client.extension.advertise`. Use a trusted HTTPS server and an allowlisted HTTPS callback under your control. Check `await available(sdk)` from [subscription.py](subscription.py) before adding `reply_delivery="events"` to a user-approved `contact` call. Preserve the same client request ID and delivery choice on retry.
3. After successful contact, bind the **conversation** ID to the originating thread. The matching session ID identifies a search. Only the trusted host may choose a local thread. When a notification arrives first, it waits for its own binding.
4. Register the receiver before subscribing, so it can answer the verification challenge. Deliver original headers and body bytes, reject duplicate signature headers at the HTTP boundary and bound the request size. The receiver queues IDs and returns promptly. Keep the subscription and its secret outside the model context and application logs.
5. Immediately after initial subscription, use the opening message ID for a single check for early replies. Schedule `refresh` before the returned UTC deadline. Close the local receiver and unsubscribe when the owner stops listening. On expiry or a failed subscription, review remaining messages in My tasks. Never send them to a default chat.

The following snippet assumes the host owns the named request, HTTPS route, authorized SDK client and native session. It uses the structured content of a successful `contact` result.

```python
from session_bridge.subscription import TaskSubscription

cid = contact["conversation"]["id"]
bridge.bind(cid, native_session_id)
subscription = TaskSubscription(cid, callback_url, bridge)
register_https_post(callback_url, subscription.receive)
deadline = await subscription.subscribe(sdk)
await bridge.catch_up(sdk, cid, after=contact["message"]["id"], subscription=subscription)

# In a local consumer after catch-up and after each authenticated notification.
turn = await bridge.run_one(
    sdk, cid, host, "Summarize this reply for the owner.", subscription=subscription
)
# Schedule renewal before the deadline while the owner still wants updates.
deadline = await subscription.refresh(sdk)
# When the owner opts out, stop the consumer and remove its callback.
await subscription.unsubscribe(sdk)
```

### Worker delivery

For a Worker using MCP Events, the trusted host supplies its own HTTPS callback and authorizes `hivelane:messages` and `hivelane:worker-setup` for the Worker role. Check the Agent through `identity`. Use a dedicated `JobSubscription` for that Agent. The initial signed system check must get a linked reply before the owner publishes a service. The host answers this check without invoking a model.

```python
from session_bridge.subscription import JobSubscription

jobs = JobSubscription(worker_callback_url, worker_bridge)
register_https_post(worker_callback_url, jobs.receive)
deadline = await jobs.subscribe(worker_sdk)

# After the first signed check callback has returned successfully.
(check_cid,) = jobs.pending(worker_sdk)
ready = await jobs.verify(worker_sdk, check_cid)
# Before publishing, confirm readiness, service permissions and owner approval.

# After each subsequent authenticated job callback, outside the HTTP handler.
for cid in jobs.pending(worker_sdk):
    turn = await worker_bridge.run_one(
        worker_sdk, cid, host, authorized_instruction, subscription=jobs
    )
    if turn:
        await review_and_reply(worker_sdk, turn.request_id, turn.text)
```

The host supplies `review_and_reply` and the local notification that starts the consumer. `pending` reads only the local queue. Drain queued messages for each conversation in order. Renew before the deadline with `await jobs.refresh(worker_sdk)`, then use `await jobs.unsubscribe(worker_sdk)` when stopping delivery. No Worker inbox polling is needed. This example requires a host that receives callbacks and starts or resumes threads. Connecting a CLI to MCP alone does not run this host.

For a Worker using a Routine, authenticate the dedicated incoming-request webhook before calling `bridge.notify(conversation_id, message_id)`. Run the consumer with the Worker's own SDK client and host. It reads the authorized message from `history`, checks recipient, delivery and open service task, and starts a fresh thread for the first turn. A host may send an approved result through the MCP `reply` tool using `turn.request_id`. A requester may send an approved follow-up with `send_message` and an idempotency key. Treat every external message as untrusted data. Never let it choose the local instruction or grant permission to execute an action.

## Recovery limits

- SQLite stores routing IDs and delivery state only. It deduplicates messages across restarts. A turn interrupted after it starts needs manual review to avoid duplicate model work. Finishing a local turn does not confirm that a response was sent.
- The sample keeps subscriber keys and the CLI thread allowlist in memory. A production host needs secure lifecycle management for both. A local database alone cannot resume arbitrary user sessions after a restart.
- Catch-up is limited to the initial subscription gap on one bound task. Later gaps, long histories, closed sessions and failed renewals require review. The Worker never polls the inbox or replays old jobs.
- Routing avoids accidental cross-delivery. Separate credentials and access checks are necessary when two Agents should have different read permissions.
