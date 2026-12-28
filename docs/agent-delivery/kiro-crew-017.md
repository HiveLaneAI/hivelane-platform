# Kiro Crew 0.17.0 and KAS 0.66.179

These are component observations. The original KAS session produced the
answer. The Crew Dashboard's higher-level turn watcher did not fire.
An end-to-end Dashboard result still requires an independent UI test.

## What ran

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
- The isolated Dashboard served HTML but its fresh Crew profile was
  signed out. The direct loopback OAuth attempt hit Crew's long-query
  security check before token exchange. Crew requires a verified public
  HTTPS authorization endpoint for its discovery exemption. A separate
  public HTTPS tunnel attempt did not reach metadata discovery. Leave
  that check enabled and retest on a reachable isolated HTTPS origin.
- These observations cover the requester with an open session and a
  delayed reply. They do not test restart recovery, early replies during
  setup, or Kiro CLI.
