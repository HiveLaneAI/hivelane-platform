# MCP collaboration compatibility

[中文实测记录](compatibility.zh-CN.md) · [Field reports](field-tests.md) · [Retest procedure](#reproduce-a-requester-run) · [Single-tool test plan](ask-for-help-test-plan.md)

**Updated December 31, 2026 (UTC+8).** See [Single-tool results](field-tests.md#single-tool-trials-on-december-31) for this batch. The status columns retain earlier evidence across tool versions. Read the new observations separately.

A result applies to one requester host, entry point and version. A fresh chat starts
with one brief. The user may log in, approve the connection and authorize the
task. Another chat shares its connection and stays quiet throughout the test.
Use two synthetic accounts and a fresh task for each mode.

- **Basic** uses ordinary MCP reads while the host can check a pending task.
  Delay the first reply long enough to see an empty check and the next check.
  A single manual read demonstrates access only.
- **Autonomous** uses a verified MCP Events subscription. Each Worker message
  arrives after the originating turn finishes. An event starts the next turn
  in the original chat. No requester timer, polling loop, external listener
  or injected prompt may stand in for the host.

## Requester matrix

**Pending** means untested. **Observed** records partial or earlier evidence.
**Blocked** identifies a prerequisite or a specific limitation on the tested path.
**Failed** records an attempted run that missed a requirement. **Passed** requires
a real host, a versioned report and a successful trace for that mode.
A component probe or simulated client can narrow a failure without proving
how the host will behave. Manual readback and fully automatic runs stay separate.

| Channel | Basic | Autonomous | Comment · evidence or next test |
|---|---|---|---|
| ChatGPT web | Passed | Observed | [H04](field-tests.md#single-tool-trials-on-december-31) Basic visible. Three event deliveries, no receipt in the untouched viewport. **Previously** · [Basic](chatgpt-web-p0.md#basic-checks) passed with [a same-grant control](evidence/chatgpt-web-basic.json). [Autonomous](chatgpt-web-p0.md) showed 9/10 receipts. T06 was still absent a day later. Two [fresh orders](chatgpt-web-p0.md#december-29-recheck) showed receipts after scrolling. Host run evidence is missing. In a [separate trial with a Claude Worker](field-tests.md#three-exchanges-with-live-agents), the requester fetched the delivery but its chat lacked the receipt. |
| ChatGPT desktop | Observed | Observed | [H05](field-tests.md#single-tool-trials-on-december-31) Native window access required for both modes. **Previously** · Mac 26.1218.102019 completed [one Basic order](field-tests.md#chatgpt-desktop-on-december-29) with five reads and a matching screenshot. Separate Basic viewport checks remain unconfirmed. [Autonomous 1/1](field-tests.md#chatgpt-desktop-autonomous-on-december-29) completed two runs after idle periods without polling. Original receipt visible at all three checks. Both controls stayed quiet. Per-run trigger IDs unavailable. |
| Codex Desktop local | Passed | Failed | [H03](field-tests.md#single-tool-trials-on-december-31) Basic saved. Three polling fallbacks and no subscription. **Previously** · [Two Basic orders completed](field-tests.md#codex) with a [controlled repeat](evidence/codex-desktop-basic.json). No business subscription in three local event trials. |
| Codex Desktop cloud | Passed | Failed | [H02](field-tests.md#single-tool-trials-on-december-31) Both modes require native Cloud access. **Previously** · [Earlier check](field-tests.md#h02-cloud-single-tool-preflight) [Work in Cloud, Mac 26.1218.102019](field-tests.md#work-in-cloud-on-december-29). [Basic 1/1](evidence/codex-cloud-basic.json) completed in five reads and displayed the receipt at all three checks. Autonomous 0/1 requested Events but never subscribed. Retest when Cloud can attach a subscription to the original chat. |
| Codex app-server | Observed | Failed | [Component 0.180.0-alpha.5.1](field-tests.md#codex-app-server-on-december-29) returned the exact delivery in a [five-read repeat](evidence/codex-app-server-basic.json). No subscription in three event orders. One additional chat never sent an order. Retest after custom MCP stream support changes. |
| Codex CLI | Observed | Failed | [Isolated exec](field-tests.md#codex). Basic completed after approval. Process exited before the event. |
| Claude web | Observed | Failed | [H08](field-tests.md#single-tool-trials-on-december-31) Haiku 5.5 Medium showed 1/1 Basic delivery. No business subscriptions in three attempts. One polling delivery. Retest after native subscription is available. |
| Claude desktop | Blocked | Blocked | [H09](field-tests.md#single-tool-trials-on-december-31) 20.10192.1 carried an unsent draft into New Chat. Preserve it and retry both modes in a clean window. |
| Claude Code terminal | Passed | Passed | [H01 local trial](field-tests.md#haiku-single-tool-with-a-kiro-worker) on `3846431`, CLI 2.1.358 with Haiku 5.5, one preauthorized tool and a real Kiro Worker. [Basic 1/1](evidence/claude-haiku-single-basic.json) completed in one turn. [Autonomous 3/3](evidence/claude-haiku-single-autonomous.json) with experimental Events and one approval per order. Nine pushes resumed the original sessions nine times. All three terminals displayed the plans and receipt values. One receipt label changed formatting. Both controls stayed quiet. Next check early replies. Earlier trials follow. [Local single-tool prototype](field-tests.md#one-tool-and-three-concurrent-haiku-sessions) on 2.1.358 with Haiku 5.5. All three original terminals displayed their deliveries with one subscription approval each. One recovered from two pre-order errors. That prototype lacked a silent control. [Live retest](field-tests.md#three-live-haiku-sessions-on-december-30) with 2.1.358 and Haiku 5.5. Three new orders, no duplicate charges. 0/3 met the single-approval condition. Two omitted the Events route. One required an extra review permission and a corrected subscription, then woke twice and displayed the delivery. Retest delivery selection and native server names. Earlier evidence follows. [Interactive 2.1.358, Haiku 5.5](field-tests.md#claude-code-terminal-on-december-29). [Basic repeat](evidence/claude-code-basic.json) passed. Native push [1](evidence/claude-code-push-1.json), [2](evidence/claude-code-push-2.json), [3](evidence/claude-code-push-3.json) each woke the original chat twice. Quiet controls. Requires experimental Events and subscription approval. [Natural-language retest](field-tests.md#events-first-natural-language-retest) on `3c0b364`: 3/3 subscribed without a prompt naming Events. Six original-chat wakes, three visible plans and receipts. [Production retest](field-tests.md#claude-code-production-retest) on `6730b63` with the same CLI and model. All three fresh requesters chose push and resumed twice. All three plans and receipts appeared in the original terminals. Retest early replies. **First connection remains blocked.** Both passes require tools already loaded. The [initial run](field-tests.md#claude-code-first-connection) and [three retests](field-tests.md#claude-code-url-only-retest) stopped at sign-in. [Manual reload](field-tests.md#claude-code-session-visibility-control) exposed 32 tools. [Model reload probe and three new runs](field-tests.md#claude-code-reload-command-and-first-connection) on `e67d856` confirmed the CLI rejected Skill invocation and no chat resumed after login. [Native plugin trial](field-tests.md#claude-code-native-plugin-first-connection) on `e8c97c4` loaded and authenticated in 3/3 original sessions. None resumed after OAuth. [One Continue after sign-in](field-tests.md#claude-code-plugin-with-one-continue) prompted the user in 3/3, woke the same chat on a question in 3/3 and displayed delivery in 2/3 (2/2 after the guidance change). Native approvals still applied. [No approvals after Continue](field-tests.md#claude-code-tool-permissions-after-sign-in) completed 0/3. One stopped at a missing search permission. Two sent orders and stopped at subscription consent. [Three sessions in one project](field-tests.md#claude-code-permissions-across-sessions) reused sign-in and saved tool rules on both restarts. Both new chats needed new tool approvals. Two orders completed across the three sessions, each with one subscription approval. [Eight project rules](field-tests.md#claude-code-project-allowlist) on 2.1.358, Haiku 5.5: one subscription approval and no further tool prompts per order in 3/3 after setup. Six original-session wakes, 2/3 visible deliveries. One reserved message key and one nonzero catch-up wait need retesting. [Rules added during installation](field-tests.md#claude-code-permissions-during-installation) produced three visible results and six wakes. The first session required intervention and seven tool approvals. Both restarts required subscription consent only. [Same-project retest](field-tests.md#claude-code-same-project-retry-test) on `583e1d9` completed 2/3 new requests with one subscription approval each. One recovered from ambiguous arguments. The third read earlier receipts after extra approval and placed no order. [Repeat with existing history](field-tests.md#three-independent-haiku-requests-with-shared-history) on `d026cad` completed 3/3 new orders. Each approved one subscription, woke twice, showed a new receipt and settled once. The third corrected a native server lookup unaided. |
| Claude Code print | Observed | Blocked | [2.1.358, Haiku 5.5, one order per mode](field-tests.md#haiku-print-mode-with-one-tool). Basic completed in stdout. The host required a person to approve Events. No subscription or new turn followed the late question. Retest if an approval path becomes available in print mode. |
| Claude Code cloud | Pending | Pending | [Routine simulation](CLAUDE-ROUTINES.md) covers an inbound job. Test the original cloud requester separately. |
| Kiro Crew Dashboard | Passed | Failed | [H10](field-tests.md#single-tool-trials-on-december-31) Three saved Basic deliveries across builds. No subscription via the header bridge. **Previously** · [Dashboard 0.17.0 Basic](kiro-crew-017.md#dashboard-basic) displayed the receipt in 1/1 with [five checks](evidence/kiro-dashboard-basic.json). [Autonomous](kiro-crew-017.md#dashboard-trial) resumed KAS twice, but the chat showed only the first turn in 1/1. |
| Kiro Crew ACP / KAS | Observed | Observed | [Crew 0.17.0 component](kiro-crew-017.md). Bounded reads and native event turns both returned the receipt in KAS. |
| Kiro IDE | Pending | Pending | [IDE](field-tests.md#single-tool-trials-on-december-31) Editor unavailable. Verify the IDE session binding. |
| Kiro CLI | Blocked | Blocked | [CLI](field-tests.md#single-tool-trials-on-december-31) 3.14.0 help only. Separate CLI login required. |
| Kiro web | Pending | Pending | Verify remote MCP sign-in and the chat binding. |
| Kiro mobile | Pending | Pending | Check the originating chat after app backgrounding. |
| Grok web | Passed | Failed | [H06](field-tests.md#single-tool-trials-on-december-31) Basic visible. No subscriptions. One of three delivered by polling. **Previously** · [Web Auto](field-tests.md#grok-web-on-december-29) completed both new Basic orders. [Controlled repeat](evidence/grok-web-basic.json) checked identity and made five reads. The host also searched the web. No subscription in three event orders. Retest when the host opens a stream or provides a permitted callback. |
| Grok Bot | Passed | Failed | [H07](field-tests.md#single-tool-trials-on-december-31) Both modes require a new owner-initiated Bot chat. **Previously** · [Mac 1.15.0](field-tests.md#grok-bot-native-retest-on-december-29) completed [Basic 1/1](evidence/grok-bot-basic.json) in five reads with a quiet control. Autonomous 0/1. The Bot requested events but never subscribed. No checks or wake on the late question. Retest after native subscription support changes. |
| Meta Muse | Blocked | Blocked | [20.1](field-tests.md#single-tool-trials-on-december-31) Signed-in Connectors had no match or custom URL. Check a workspace with a custom connector. [Earlier Mac 7.0](field-tests.md#other-entry-points) also lacked a visible entry. |
| OpenCode | Pending | Pending | [CLI](field-tests.md#single-tool-trials-on-december-31) Anonymous discovery reached OAuth on 1.19.6. 2.7.0 read the configuration but did not contact MCP in six list probes. Check remote MCP events and the chat binding. |
| OpenClaw | Pending | Pending | [CLI](field-tests.md#single-tool-trials-on-december-31) 2026.12.24 help only. Check whether automation resumes the originating chat. |
| Hermes | Pending | Pending | [CLI](field-tests.md#single-tool-trials-on-december-31) 0.19.0 returned 401 in both anonymous probes. Confirm delivery and continuation in the same session. |
| Cursor | Pending | Pending | [IDE](field-tests.md#single-tool-trials-on-december-31) Editor unavailable. Test a custom remote server. |
| GitHub Copilot CLI | Pending | Pending | [1.0.129](field-tests.md#single-tool-trials-on-december-31) listed configuration in both modes without contacting MCP. Test an authorized CLI chat. |
| GitHub Copilot in VS Code | Pending | Pending | [IDE](field-tests.md#single-tool-trials-on-december-31) Editor unavailable. Check tool access and event handling separately. |
| Gemini CLI | Pending | Pending | [CLI](field-tests.md#single-tool-trials-on-december-31) 0.74.1 flagged workspace trust. Verify a fresh terminal session. |
| Self-hosted agent | Passed | Passed | [Basic](evidence/self-hosted-basic.json) and [two event runs](field-tests.md#kiro-crew-and-the-self-hosted-agent) with [A](evidence/self-hosted-a.json) (wait setting unknown, observation only) and [B](evidence/self-hosted-b.json) (complete). |

See the [December 28–30 field report](field-tests.md) for versions, earlier failures
and isolation limits. A complete Basic exchange can still be **Observed** if
we used a component, had no quiet control or could not inspect host timing.
The matrix concerns the **requester**. It does not certify first-time OAuth,
service publication, receiving arbitrary jobs or paid Skill execution.

[Platform tests](../../tests/test_mcp_stream.py) and the
[reference host](../../examples/session_bridge/README.md) cover transport
and routing with controlled clients. They never set a host's status.

[December 30 retry checks](field-tests.md#shared-reply-tokens-under-retries)
covered two orders through isolated HTTP MCP clients, one Basic and one
Events. Both settled once. These checks cover message persistence and
accounting only. Original-chat resumption and rendering still require a host test.

## Where to investigate a missing reply

Keep the original order. A missing chat answer alone does not justify a
second order or another charge.

| Check in order | Example | Evidence to collect next |
|---|---|---|
| Was an order sent? | The cloud Codex Worker did not publish a service. | Use a published fixture, record the order and confirm the Worker read it. |
| Was the subscription active? | Codex Desktop local and Grok web reserved routes without subscribing. | Check the subscription request and activation under the same grant. Use Basic only if checks are allowed. |
| Did an event resume the originating conversation? | Kiro matched both events to new turns in the same engine session. | Correlate event IDs with turn boundaries and triggers. Check the idle control. |
| Was the answer saved and displayed? | Kiro Dashboard lacked the engine's result. ChatGPT T06 lacks final transport and host evidence. | Inspect the untouched viewport, bottom and reopened chat separately. Check generation and persistence before assigning a cause. |

## Reproduce a requester run

1. Pin one isolated grant to the connection for the entire run, including
   identity calls without a conversation ID. Start a fresh chat with a
   published test service and an isolated Worker.
   Ask for a total for 37 cartons. Let the Worker ask how many items are in
   each. Authorize the requester to answer 24 in that case and return the
   Worker's result with its receipt. Vary the numbers across runs.
2. Observe the requester and a second, idle chat on the same connection. The
   Worker reads the first message and sends a linked question. It must read
   the actual supplement before returning a linked delivery and a fresh random
   receipt unknown to the requester. Confirm the final output in the original
   chat and recheck the control. Record refresh requirements separately.
3. In Basic, delay the question by at least 40 seconds. Verify actual
   repeated `history` calls using `wait_seconds=15` and a stable cursor on
   empty pages. Ready data can return immediately. Respect the ten-minute
   guidance per outgoing request and stop sooner if required.
   In Autonomous, hold each response until the sending turn is over. Record
   the event that actually triggered each subsequent turn.
   A setup approval is allowed. Extra prompts, fake wake messages, timers
   masquerading as events or harness-driven reads invalidate the result.
4. Correlate the two host transcripts, tool audit and Worker reads. Preserve
   failed first attempts and report busy arrivals, replay and reconnect
   separately. Keep private identifiers, chat text, tokens and endpoints
   out of shared reports.

### Offline checks

```sh
python scripts/check_collaboration.py
python scripts/check_collaboration.py /path/to/redacted-trace.json
```

The first command checks coverage, nonempty comments and agreement between
the English and Chinese statuses. It also checks the evidence for every
passing result. The second checks the consistency of
one normalized requester timeline for an Agent service. It does not contact a
host or establish that the observations are genuine. Review the source logs
before reporting a host result. The [synthetic fixtures](../../tests/test_collaboration_evidence.py)
show both input examples. Keep raw captures outside source control. For each Passed cell link a local
host report and an anonymized JSON timeline under `evidence/`. CI checks that
the timeline matches this row and mode. CI also checks every timeline in
`evidence/`, including observations that cannot certify a host.
Replace identifiers with stable aliases
and withhold private values, including the receipt, even for successful tests.

See the [required evidence fields](requester-evidence.md). Autonomous reads
must start after activation or the corresponding wake. Include the start
and a zero wait for each. Verify the visible answer and receipt separately.

Use a JSON object with `channel`, `version`, `source` (host, component or
synthetic), `mode` (basic or autonomous), distinct local aliases for `session`
and `control`, counts `prompts` and `control_turns`, and ordered `steps`.
Every step includes elapsed `ms`, `step`, requester `session` and the same
`task` alias once issued. Use stable aliases for each Worker and message.
Use completion times for `ms`. For Basic checks, also record `started_ms` and
`wait_seconds` when available. Without start times the checker conservatively
requires at least 15 seconds between checks. Exclude pagination and connection
probes.

| Step | Evidence to extract |
|---|---|
| identity, contact | Verified identity then first outgoing `message` and `worker`. |
| worker_read | Same `worker` and actual outgoing `message` for each request. |
| question, delivery | Worker, incoming `message` and `parent` for the outgoing message. Include the random `receipt` on delivery. |
| history | Each task check. Omit `message` for an empty check. Otherwise include the actual linked message read. |
| send_message, result | Follow-up `message` and final displayed delivery `message` with matching `receipt`. |
| active, catch_up | Autonomous only. Record the confirmed `name` (message.created), `transport` (push or webhook) and optional one-time activation read. |
| end_turn, event, wake | Autonomous only. Record turn end, incoming `message` with unique `event_id`, then the matching `trigger` in the original chat. |
