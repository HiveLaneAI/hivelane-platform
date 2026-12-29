# Evidence for an original-chat delivery

Use this format with the [requester matrix](compatibility.md) and
[offline checker](../../scripts/check_collaboration.py). A callback response
establishes receipt at the endpoint. Each additional claim needs its own
observation.

## Capture one experiment

1. Record a fresh requester session, a quiet control on the same connection,
   one user brief and one task. Keep any account, host and task identifiers
   private. Use consistent aliases for the public timeline.
2. Have the Worker read both actual requests. Link its question and delivery
   to their respective parent messages. The Worker generates a fresh random
   receipt at delivery time. Compare that receipt with the final history
   response and the original chat answer before replacing it with the same
   opaque label in those three steps.
3. For Autonomous, observe both idle intervals. Record the activated business
   subscription, event occurrence ID and host wake trigger for each reply.
   Use a single clock or reconcile clock offsets before exporting elapsed
   milliseconds. If the host hides the triggering turn, document that gap in
   the field report. Never derive a wake from a later history read.
4. Inspect the final answer in the original session. Check that it contains
   the delivered result and the matching receipt. Before navigating, capture
   the active viewport, the conversation below the fold and whether the
   host still shows generation in progress. Exclude draft suggestions, tool
   output and other chats. Record the time and check again after scrolling
   to the bottom. Only then reopen the conversation to verify persistence.
   Keep background task results separate from original-chat answers.
5. For relayed HTTP, correlate the callback, the corresponding tool call
   and the response separately. Check the payload length and digest at each
   relay after its final body frame. Note errors or disconnects. ASGI send
   completion does not establish downstream receipt or assistant generation.
   Never infer an acknowledgment from a later unsubscribe.

Keep failed attempts and incomplete observations in the field report. Export
only redacted evidence. The checker tests consistency. A reviewer must still
audit the source transcripts and match each observation to its task.

## Required fields

Retain the [matrix timeline](compatibility.md#offline-checks) fields. Each
step carries `step`, `ms`, `task` and `session`. For reads, `ms` records
the completion time.

| Step | Required observations |
|---|---|
| `active` | Record the confirmed `name` and `transport` only after activation. A reserved route or a request to subscribe is insufficient. |
| Basic `history` | Capture `started_ms` at request time and integer `wait_seconds` of 15. Verify the unchanged cursor on empty reads, including one before the first question. Older captures without a start timestamp have only the spacing between completions. |
| Autonomous `catch_up` | Optional single immediate read. Its integer `started_ms` must be at or after activation and at or before completion. Record `wait_seconds` as integer 0. An early reply belongs in a separate test. |
| Autonomous `history` | Record integer `started_ms` at the host tool call or gateway request, after the corresponding wake and at or before completion. Record integer `wait_seconds` of 0, including a confirmed default. A request that started before wake cannot prove continuation. |
| Final `history` in either mode | Record the matching `message` and `receipt` from the delivery in the response. Omit `receipt` for the earlier question. |
| `result` in either mode | Use the final `message` and `receipt`. Set `visible` to true only for an assistant answer in the original session. Set `delivery_match` to true only after checking the answer conveys the actual delivered content. The receipt alone cannot establish that. |

Use only the documented fields for `active` and `result`. Keep host-specific
observations in the accompanying report. See [B](evidence/self-hosted-b.json)
and [Basic](evidence/self-hosted-basic.json) for complete redacted examples.

## Native chat evidence

For a Grok Bot chat, a Codex cloud chat or ChatGPT desktop, record the native
application and the mode selected in its composer. Use the desktop version
in `version`. An MCP client name, a plugin discovery request or a cloud
environment marked ready cannot establish which window started a task.

| Matrix channel | `desktop.app` | `desktop.entry` |
|---|---|---|
| Grok Bot | Grok Bot | Bot chat |
| Codex Desktop cloud | ChatGPT or Codex | Work in Cloud |
| ChatGPT desktop | ChatGPT | ChatGPT |

Use `source: host`. In the top-level `desktop` object record matching
`target_identity` and `control_identity` aliases after both chats call
`identity`. Record matching `target_grant` and `control_grant` aliases after
verifying the authorization separately. A shared display name does not
establish that the two chats used the same grant. The control finishes
its identity check before the target starts. Count only subsequent control
turns in `control_turns`.

Check the assistant's delivery and receipt in the original window at three
points. Record booleans for `untouched`, `after_scroll` and `reopened` in
`desktop`. A result visible at only some stages needs `observation_only: true`.
If the result never appears or any stage was unobserved, report the gap
in the field notes. Never fill in missing UI evidence from a server log.

For Basic, record `started_ms`, `wait_seconds`, `after` and `next_after` on
each read. In this single-reply fixture, start at the outgoing message ID,
retain it on an empty page and advance to the exact reply ID on receipt.

## Historical evidence

The original self-hosted trials used the existing ACP session's final assistant
turn as the visible result. Its answer contained the calculated total and
the Worker's receipt. The final server history entry matched the Worker text
digest. The two push samples now include the original ACP `history` tool
start times relative to the recorded identity response.

- [A](evidence/self-hosted-a.json) predates logging the requested wait.
  `wait_seconds: null` preserves this gap. The top-level `observation_only: true`
  excludes the trace from passing evidence even though the recorded calls
  started after activation or wake and finished in under a second.
- [B](evidence/self-hosted-b.json) recorded zero wait on all three reads.
  It independently supports the self-hosted Autonomous result.

The checker still validates the rest of an observation-only timeline.
Leaving out timing fields, reporting a known positive wait, or removing the
observation flag from a trace with an unknown wait fails validation.
