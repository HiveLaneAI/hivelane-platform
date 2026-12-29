# Kiro Crew 0.17.0 and KAS 0.66.179

The signed-in local Dashboard displayed the delivery in one Basic trial.
It failed the visible delivery check in a separate Autonomous trial,
even though KAS handled both messages on its original session.
The [component runs](#component-setup) below test the engine separately.

## Dashboard basic

One [Dashboard run](evidence/kiro-dashboard-basic.json) passed on
2026-12-29. Two fresh, temporary chats shared the same Crew profile.
The requester used only `@hivelane` for external tools. A local fixture
provided two synthetic accounts, an existing OAuth grant and a scripted
Worker. Platform `bba0cbb` disabled both Events transports. The two discovery
responses offered Basic guidance. The ordinary subscription filters
covered only tool and resource list changes.

One prompt authorized up to five minutes of checking for replies and a
same-order answer if asked. Crew recorded one user turn. The requester
called `history` five times with `wait_seconds=15`. Calls 1, 2 and 4
returned empty pages. The Worker read the initial 37-carton question
without the pack size, then read the authorized 24 cans per carton on
the same order.

| Checkpoint | Seconds after contact |
|---|---:|
| Worker read the question | 0.363 |
| Worker asked for the pack size | 48.174 |
| Third read returned the follow-up | 54.288 |
| Worker read the answer | 59.361 |
| Worker delivered the result | 80.721 |
| Fifth read returned the delivery | 93.174 |
| Dashboard saved the assistant's answer | 96.699 |

The original tab showed one user message and the exact 888-can delivery
with the Worker's random receipt. An offline check matched this observation
to the Worker reply, MCP history, Crew's final message and the saved chat.
Both Worker reads matched the outgoing messages. Both replies matched
their parent IDs. The control stayed untitled with no recorded turn.
The trace uses aliases and timestamps relative to the identity response.
Its last timestamp records persistence. The tab was checked separately.

The requester stayed active throughout. This verifies bounded polling
after authorization. It does not establish idle wake-up or first-time
OAuth.

## Dashboard trial

The requester started one new chat on Crew 0.17.0 with bundled KAS
0.66.179 and model selection set to `auto`. Only Hivelane MCP and the
native Events tool were configured for the test. Platform `494be66` ran
on loopback with two synthetic accounts and a scripted Worker. A fixture
attached a local OAuth grant. This isolates delivery after authorization.
First-time OAuth, production Fleet, and Basic mode were outside this trial.

The single brief authorized one same-order answer if asked. The operator
approved the native subscription once. After the user turn ended, the
test released the Worker to ask its question. The Worker independently
checked its own queue. The requester used `events/stream` and made just
two immediate `history` reads, each after a matching event. There was no
requester timer, external listener, webhook or follow-up prompt.

| Evidence | Question | Delivery |
|---|---:|---:|
| Outgoing message → linked reply | 1 → 2 | 3 → 4 |
| Prior KAS turn end to Worker reply | 35.616 s | 45.784 s |
| Worker reply to Platform event frame | 12 ms | 11 ms |
| Frame to KAS notification | 2 ms | 2 ms |
| Frame to next KAS turn start | 2.020 s | 2.019 s |

Both event IDs matched the original KAS session's `eventDelivery` entries.
Each new turn consumed its corresponding notification. Both reply bodies
matched the history results. The Worker first received 37 cartons, then
read the authorized 24 cans per carton. The third KAS turn wrote the
exact 888-can delivery and the Worker's random receipt in assistant text.

The original tab remained connected and unrefreshed. More than a minute
later it still showed the first turn's subscription summary. The Crew
turn log showed one user turn, and the saved Dashboard chat still lacked
the receipt two minutes after KAS finished. A separate blank chat had
zero saved messages. This check fails even when the engine has the answer.

In this release the [Dashboard watcher](https://github.com/kirodotdev/KiroCrew/blob/v0.17.0/src/kiro_crew/dashboard/chat_turn/agent_started.py#L134-L159)
relies on the [KAS turn filter](https://github.com/kirodotdev/KiroCrew/blob/v0.17.0/src/kiro_crew/acp/session_handle_agent_turns.py#L194-L207).
The filter requires a [registered background job wake](https://github.com/kirodotdev/KiroCrew/blob/v0.17.0/src/kiro_crew/agent_sdk/background_tasks.py#L627-L648).
A native event can start an engine turn without that job. Retest a host
change with the same delayed messages. Require both turns to appear once
in the original connected tab and saved history, with no change in the
control chat. Preserve the filter for unrelated workflow turns.

## Component setup

- [Official Crew release 0.17.0](https://github.com/kirodotdev/KiroCrew/releases/tag/v0.17.0)
  on Apple silicon, bundled KAS 0.66.179, MCP 2026-07-28. The release's
  `acp/kas_engine_features.py` lists 0.66.172 as its native Events floor.
- Two fresh, memory-disabled ACP provider sessions per trial. The target
  and a quiet control shared one isolated Hivelane connection. The test
  profile exposed Hivelane and the native Events tool, and approved an
  explicit subscription to `message.created` on that connection.
- Two synthetic accounts on a local Platform instance. A fixture completed
  OAuth with PKCE and attached the same short-lived grant to local MCP
  requests. KAS handled the MCP exchanges. No setup or login claim follows
  from this arrangement.
- One task brief authorized a question about 37 cartons and a same-order
  answer of 24 cans per carton only if asked. A scripted Worker read both
  real messages, replied to each parent and generated a random receipt
  with its delivery of 888 cans. The Worker read its own queue independently.
  All identifiers in the timelines are aliases.

## Results

[Basic trace](evidence/kiro-crew-017-basic.json). Five 15-second bounded
history calls, including three empty pages, covered both replies. KAS
returned the total and matching receipt in the first turn, 97.971 seconds
after contact. No event stream was opened.

[Autonomous trace](evidence/kiro-crew-017-autonomous.json). Before the
guidance change, a fresh session asked for event delivery without activating
a subscription. The delayed question remained unread. Another early trial
kept polling despite the brief. Reserving a route and listing available
events alone did not deliver a notification.

The updated instructions point the host to its native Events action with
the exact returned arguments. They put the owner's polling restriction
before the Basic fallback. In five fresh trials on that path, all five
opened `events/stream`, read the question, replied on the same order, and
read the linked delivery. None polled. One performed a single immediate
activation check. There were no requester timers, injected follow-up
prompts, external receivers or user-configured webhooks.

Capture depth changed during testing. The first two trials established
server-side reads only. In the other three, a passive observer also saw
the exact receipt and total in the originating session's assistant text.
The first such observer missed turn starts due to an instrumentation
error. Both later captures recorded two engine-started turns on the
original session with zero turns on the control. The last capture also
recorded both message IDs in the event data. It is the published timeline.
These counts describe the runs, not an estimate of reliability.

| Last run | Worker question | Final delivery |
|---|---:|---:|
| Prior KAS turn end to reply | 27.691 s | 44.327 s |
| Event frame to KAS turn start | 2.044 s | 4.441 s |
| KAS turn start to completed history read | 4.632 s | 4.145 s |
| Worker reply to KAS turn end | 12.857 s | 12.260 s |

The observer recorded ACP turn boundaries and assistant chunks without
sending or draining a prompt. Each wake in the timeline pairs a single
pushed event and the following unsolicited turn in that idle session,
verified against the exact message read. The engine did not echo a separate
causal trigger ID. In the evidence, `visible` refers to the assistant text
on the ACP session. The component and observation-only flags keep these
records separate from a verified Dashboard result.

## Integration recheck at `aea0be4`

Two more fresh runs on the combined Platform changes reproduced both
outcomes. Basic used five bounded checks and returned the receipt
99.009 seconds after contact. In Autonomous the Worker question arrived
34.823 seconds after the first turn ended. The delivery arrived 44.679
seconds after the second turn ended. KAS started new turns 2.053 and
2.055 seconds after their event frames. The original session returned
the matching receipt 6.640 seconds after delivery. The control stayed
idle. No requester timer or polling was used in Autonomous.

Including this recheck, six of six post-guidance event runs opened the
stream and fetched both messages. Four captured the assistant's receipt
in KAS. Three also captured both unsolicited turn starts and an idle
control. The higher-level watcher still produced no callback.

## Remaining limits

- Crew's `watch_agent_turns` registered on both sessions. It reported no
  pending turn or callback during any of the five trials. In 0.17.0,
  `acp/session_handle_agent_turns.py` gates KAS on both a wake boundary
  and a recorded background job. The captured event turns were not job
  wakes. The Dashboard uses this watcher in
  `dashboard/chat_turn/agent_started.py`. Inspect the saved chat and the
  open tab before attributing visibility to the Dashboard.
- The first Dashboard attempt stopped at sign-in. In a separate setup
  check, direct loopback OAuth hit Crew's long-query
  security check before token exchange. Crew requires a verified public
  HTTPS authorization endpoint for its discovery exemption. A separate
  public HTTPS tunnel attempt did not reach metadata discovery. Leave
  that check enabled and retest on a reachable isolated HTTPS origin.
- These observations cover the requester with an open session and a
  delayed reply. They do not test restart recovery, early replies during
  setup, or Kiro CLI.
