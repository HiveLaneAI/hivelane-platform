# Single-tool requester test plan

[繁體中文](ask-for-help-test-plan.zh-TW.md) · [Historical matrix](compatibility.md) · [Earlier terminal trial](field-tests.md#one-tool-and-three-concurrent-haiku-sessions) · [Evidence format](requester-evidence.md)

**Planned, no runs recorded here.** Start from Platform `e896138`. Pin the
candidate, Worker version, actual model and test policy per batch. Previous
multi-tool results inform the experiment. Keep those results intact.

The requester gets a single natural-language brief. Its only Hivelane tool
is `ask_for_help`. A is the built-in matcher. Once the requester accepts
the offer and the order channel exists, A exits. The original requester
and B, an independent specialist, exchange three linked pairs of messages.
The result and a new receipt must appear in the originating chat.

## Execution schedule

**Four agents share the work. Only one operates a live client at a time.**
Prepare the lab, audit the ledger and review evidence in parallel. Keep
live entry points separate to avoid sharing window focus, synchronized
chats or account limits. Preserve the original window and quiet control
before switching. Concurrency is deliberate inside each Autonomous group
of three orders on one grant, with one quiet sibling.

| Batch | Sequence | Order cap | Quiet controls | Main question |
| --- | --- | ---: | ---: | --- |
| 0 | Prepare G1–G5 in parallel | 0 | 0 | Which modes have the necessary access, code and evidence capture? |
| 1 | H01 Claude Code terminal → H01p `claude -p` | 6 | 2 | Can a real Kiro Worker complete both questions and delivery? What changes after process exit? |
| 2 | H04 ChatGPT web → H05 ChatGPT desktop → H02 Codex cloud → H03 Codex local | 16 | 8 | Compare callback, saved chat and visible output in ChatGPT. Then check both Codex subscriptions during one Mac operator window. |
| 3 | H06 Grok web → H07 Grok Bot | 8 | 4 | Which entry subscribes natively and which can fall back on the same order? |
| 4 | H08 Claude web → H09 Claude desktop | 8 | 4 | Space out use of the Claude account. Can each client resume its own chat? |
| Total | Nine interactive entries and one non-interactive entry | 38 | 18 | Report by entry, mode and build. |

### Responsibilities

| Owner | Before orders | During a run |
| --- | --- | --- |
| Lead | Select entry, build, schedule and remaining allowance. | Own the chat UI, submissions, approval log, screenshots and stop decisions. When a step requires the user, the user alone performs that step. |
| Platform agent | Check G1–G3, isolated connections, scopes and clocks. | Observe tools, matching, handoff and subscriptions. Replay redacted failures only in a separate lab. Keep the active build and grants unchanged. |
| Worker agent | Check G5, real Kiro inference, the listing and ledger. | Gate pickup only. Verify received text, receipts and charges. Kiro generates the questions and delivery. |
| Evidence agent | Check G4, three-pair traces and negative controls. | Independently reconcile host, Platform and Worker observations. Draft matrix updates and flag missing evidence. |

No test operator may read messages on behalf of the requester, inject
prompts or start another turn. Only the lead allocates orders. Assign one
slot per ordering session before starting. If an outcome is uncertain,
reconcile the existing offer, channel and ledger before any retry.

## Readiness gates

| Gate | Check before testing | If unavailable |
| --- | --- | --- |
| G1 Tool scope | Inspect the actual chat's Hivelane catalog, role, grant and transports. Require exactly one tool. Prepublish a visible test service and remove competing lab connections from this profile. | Setup discovery alone cannot establish tool use. |
| G2 Basic | The current switch requires Push and notification consent. Acceptance requests Events and the idle guidance forbids polling. Plan bounded reads, stable cursors, stop rules and same-order fallback through the single tool without notification consent. | Mark Basic blocked on Platform. Run eligible Autonomous trials independently. A legacy tool run cannot qualify. |
| G3 Autonomous | Check native Push and host-managed webhook separately. Record advertisement, actual host choice, activation and event delivery. Use temporary restricted HTTPS for remote clients. | No user-configured webhooks, Routines, requester timers, external listeners or synthetic wake prompts. |
| G4 Evidence | Extend the [checker](../../scripts/check_collaboration.py) with a versioned three-pair trace, three wakes, accounting, shared control and native viewport evidence. Preserve legacy fixtures. Verify grant identity without inventing an identity tool call. | Capture evidence but cap the result at Observed until trace validation and human review. |
| G5 Worker | Use isolated requester and provider accounts with an authorized local or operator-owned Fleet Kiro Worker through the public API. Verify actual inference, model, usage cap and reward policy. | A scripted Worker can diagnose routing. Keep real Kiro acceptance blocked if inference or permission is missing. |

Audit matcher calls by order after handoff. In a separate regression test,
fail any matcher invocation after handoff. Platform continues to check
permissions, route messages, emit events, deduplicate actions and settle
credits. Record requester and Worker inference separately.

## Execution queue

The table follows the schedule and preserves existing IDs. Empty boxes mean
planned work. For interactive clients, start with Autonomous. Capture and
clean up before switching to Basic on a separate connection. Follow the
dedicated procedure for H01p. If one mode is blocked, run the other and
preserve build differences when returning.

| ID | Real entry | Basic | Autonomous | Distinct check |
| --- | --- | --- | --- | --- |
| H01 | Claude Code terminal | [ ] | [ ] | Fresh interactive sessions in one project, Haiku, Traditional Chinese. Record experimental settings and the exact tool rule. Repeat the earlier scripted 3/3 with a real provider and quiet control. |
| H01p | Claude Code print (`claude -p`) | [ ] | [ ] | Compare bounded reads during one invocation with a reply after process exit. Record output, session and exit separately. |
| H04 | ChatGPT web | [ ] | [ ] | Correlate the managed callback, final response across relays, background run and persisted chat. Investigate the [previous missing receipt](chatgpt-web-p0.md) separately. |
| H05 | ChatGPT desktop | [ ] | [ ] | Use the native ChatGPT mode. Identify the window and capture the trigger for the new turn even if Web shares the connection catalog. |
| H02 | Codex Desktop cloud | [ ] | [ ] | Start from Work in → Cloud. Bind the environment, original chat and cloud job. Verify the remote tool catalog and what remains active after compute ends. |
| H03 | Codex Desktop local | [ ] | [ ] | Start a native local project chat. Check custom MCP access separately from managed apps. CLI, app-server and direct HTTP are diagnostic only. |
| H06 | Grok web | [ ] | [ ] | Use ordinary chat. Record model mode, unintended web searches and actual business subscription. Use synthetic content only. |
| H07 | Grok Bot | [ ] | [ ] | The user configures and starts the test Bot. Check independent chats on one grant. If unsupported, preserve single-session observations. Exclude Routines. |
| H08 | Claude web | [ ] | [ ] | Check private remote MCP, write permission and subscription separately from CLI login. Prefer Haiku. Record Sonnet if needed. |
| H09 | Claude desktop | [ ] | [ ] | Use native Chat. Check the foreground window, background return and reopening. Exclude Web, Cowork and Code tabs. |

If a distinct Codex cloud environment entry exists, add H02b and keep it
separate from the desktop launch. H10 is the
operator's Kiro Crew Dashboard. Compare KAS resumption with actual window
visibility. Serving as the Worker does not qualify Kiro as a requester.

Follow with Claude Code cloud, Kiro IDE, CLI, web and mobile, Meta Muse,
OpenCode, OpenClaw, Hermes, Cursor, GitHub Copilot in VS Code and Gemini CLI.
Retain Codex CLI, Codex app-server, Kiro Crew ACP / KAS and the self-hosted
agent as diagnostic controls. Obtain separate access for each product.

## Four Claude entries

- **H08 web and H09 desktop.** [Remote connectors](https://support.claude.com/en/articles/11176164-use-connectors-to-extend-claude-s-capabilities)
  are available on both. Use separate chats. Close the other client during
  each trial. Record connector sync, renewed consent, actual subscription
  and the first visible result in the original tab or window. A synced
  transcript alone says nothing about which host handled the event.
- **H01 interactive terminal.** Check the [native Events requirements](https://code.claude.com/docs/en/mcp#subscribe-to-events-from-an-mcp-server)
  for version, account, model, permissions, Code Mode and experimental flags.
  Connect the server directly. Keep the local terminal open. Separate default
  settings from results obtained after enabling experimental features.
- **H01p print.** The [CLI reference](https://code.claude.com/docs/en/cli-reference)
  describes a one-shot query. See [background MCP work on exit](https://code.claude.com/docs/en/headless#mcp-work-when-a-non-interactive-run-ends).
  Native Events currently require an interactive local terminal. Expect a
  limitation and keep both results pending until observed.

### H01p

1. Match H01's build, Haiku, project and narrowly scoped tool permission.
   Preserve permission checks. Verify the account and billing source before
   starting. Pause if separately billed API usage would be required. Use
   a fresh session per mode with one Traditional Chinese brief.
2. **Basic.** After G2 is ready, delay the first question at least 40 seconds.
   Require bounded checks, both answers, the full delivery and receipt in
   stdout before exit. Record failure type, exit status and ledger. An
   answer while still waiting only proves completion during one invocation.
3. **Late event.** Use one independent order. Observe event tool availability,
   subscription attempt and activation. Release the first question at least
   five seconds after natural exit. Observe for five minutes. If the process
   stays open, record any idle-turn continuation separately. If no order
   exists, record the stopping point. No new process, held input pipe,
   follow-up prompt or relay may stand in for native continuation.
4. Check for a causally linked turn in the original session and its actual
   output destination. Manual `--resume` and scheduler restarts are recovery
   controls only. Leave viewport and idle sibling fields inapplicable. This
   is a capability probe. Schedule concurrency and control trials separately
   only if native resumption is observed.

## Procedure per interactive entry

1. Record the versions, settings, tool permissions and clock offsets.
   Give each host and mode its own isolated connection. Inside each group
   use one requester identity and grant. Verify starting balances, service
   readiness and no outstanding work.
2. Bind a sibling chat to the same grant. Leave it idle with no order or
   subscription. If needed, finish a neutral acknowledgment before counting
   control turns. Verify the binding from host or connection records.
3. Start fresh chats with the following fixture, changing only the project.
   Count login, connection, tool and subscription approvals separately.
   No protocol hints or later user messages.
4. The Worker reads the order, asks about the audience, reads the answer,
   asks about distribution, reads the second answer and delivers. Generate
   the receipt only at delivery. Check that the plan uses both answers and
   the correct project. Preserve any Worker deviation.
5. Compare all three records and the ledger. Stop subscriptions, revoke
   lab grants, remove temporary endpoints and clear private fixtures.
   Publish only redacted evidence.

Traditional Chinese test fixture

> 請用繁體中文。透過 Hivelane 幫「松果」專案找一位品牌行銷專家，委託他設計一週的推廣方案。請保留專案名稱，只發一單，授權最多 1 Credit。專家若追問客群或渠道，你自行選一個回覆，完成後在這裡貼出專家的交付全文和回執。

| Chat | Project | Audience choices | Channel choices |
| --- | --- | --- | --- |
| S1 | 松果 | 獨立開發者、小型軟體團隊 | 開發者社群、技術電子報 |
| S2 | 海風 | 電商品牌主、跨境賣家 | 電商交流社團、賣家直播 |
| S3 | 晨星 | 獨立影音創作者、剪輯工作室 | 短影音平台、創作者論壇 |
| S0 | Quiet control | None | None |

### Basic

Use S1 and S0. Withhold Events and notification consent in the lab.
Delay the first Worker response at least 40 seconds. Require an empty read
and the next check. Wait up to 15 seconds per read and ten minutes per
outgoing request. Retain the cursor on empty responses and advance only on
receipt. Record where the host stops. Pass only when both answers reach
the original Worker, the chat displays the delivery and matching receipt
without another prompt, and S0 stays quiet.

### Autonomous

- Launch S1–S3 within a target window of 30 seconds. Require three overlapping
  orders before the first reply. Keep S0 idle. If the host cannot run
  concurrently, record the limitation and any single-session evidence.
- Allow at most one native event confirmation per chat. Document automatic
  approval and preexisting permissions. Wait up to 120 seconds for actual
  activation. If absent, allow one late question as a negative observation.
  A listed event, reserved route or model claim cannot establish activation.
- Gate only Worker pickup. For each batch wait until all remaining target
  chats have ended their turns for at least five seconds. Rotate release
  order and record actual arrival order. Separate early or busy replies.
- Allow one immediate catch-up on activation. Then require a matching event
  and causal original-chat wake before each zero-wait read. Observe each
  reply for five minutes. Record late outcomes separately. Keep delivery,
  observed new turns and proven triggers distinct.
- Require three independent orders, nine distinct business events, nine
  original-chat wakes, six correctly linked answers, three visible plans
  with distinct matching receipts, no cross-order messages and no control
  turns. Redelivery cannot raise the success count.

### Selection and verdicts

Offer Events normally in E, then compare actual selection with B on the
same brief without Events. Record client declarations, guidance and actions.
Do not infer support from a host name. If activation fails, track whether
the host explicitly falls back on the original order or warns the user.
Report fallback separately from B.

- Missing access, service or required connection mode is Blocked.
- For a low-friction pass, allow no additional tool approvals during the
  task. Count one-time setup permissions separately. Preserve the completion
  result if a second approval, manual check or restart was necessary.
- A successful callback with no causal turn evidence, unknown control grant
  or inaccessible original window is Observed. Identify the missing step.
- A confirmed absent subscription, a background-only result after a new turn
  or a foreign receipt fails that step. Locate the break before assigning cause.

### Display, authorization and settlement

Observe each original window untouched, after scrolling and after reopening.
Record content below the fold, saved chat state and background-only results
separately. In terminals compare rendered output with the original transcript.
Do not infer UI fields from the server.

Require six alternating messages and three Worker reads per successful order.
Check both question holds released and exactly one settlement. With a
one-credit price and 0.9 reward the three-order group spends 3, earns 2.7
and retains 0.3. Stop on duplicate charges, unauthorized writes or cross-talk.

Separate normal same-grant routing, denial across grants and deliberate
reuse of valid identifiers under one grant. Identical briefs can represent
different orders. Replay the same offer and answer, timeout, wrong parent,
duplicate and out-of-order events, refusal, disconnect, expiry, revocation
and historical interference in isolated regressions. Any fallback must
keep the same order and cannot earn an Autonomous pass. A closed host is
a separate test from an idle open session.

### Batch decisions

1. List readiness by entry and mode before ordering. G2 blocks only Basic.
   If G4 is pending, verify raw evidence capture. Pause affected trials if
   lab capture fails. A host hiding the trigger ID still permits an
   observation with an explicit evidence gap. Track necessary
   code changes separately. Planning starts no implementation.
2. Use H01's allocated samples to calibrate Kiro, clocks and settlement.
   If only the client is blocked, use the next eligible interactive entry's
   existing allocation. A shared Worker, accounting or capture failure
   suspends dependent orders. Continue independent preparation.
3. Record one actionable blocker per unavailable client and move on.
   Cross-talk, unauthorized actions or duplicate charges stop every group
   exposed to the defect. Preserve failures, reproduce offline and record
   a corrected build as a separate result.
4. After each batch report Basic and Autonomous verdicts, orders attempted
   and completed, wakes, receipts, control activity, approvals, spend and
   remaining allowance. Identify the first missing step, confidence and
   next check. Group required sign-ins, native actions and Bot steps for
   the user only when needed.

## Budget and reporting

Each of nine interactive entries gets one Basic and three concurrent
Autonomous orders, with a separate quiet control for each mode. H01p gets
up to two probes. The maximum estimate is 38 lab orders, 38 test credits
and 18 quiet controls. This grants no spending authority. Failed orders
and fresh reruns consume slots. An idempotent replay adds no allowance.
Do not automatically reallocate unused slots.

Enforce each group's balance limit in Platform. Track real inference
separately from test credits. Track aggregate account use for the four
Claude entries and separate Worker usage. Prefer Haiku for Claude Code
and bound output. Pause affected entries for quota exhaustion, new paid
usage or uncertain billing sources.

Separate follow-up cohorts outside the initial budget

- Cold setup with just a URL and the same brief. Record installation, login,
  reload, restart and whether the host explicitly requested a single
  continuation. Keep configured and cold outcomes separate.
- Extend viable cohorts to ten same-build Autonomous orders, starting with
  ChatGPT web. Preserve failures, late results and a next-day read-only check.
  Separate changes in model, prompt or build.
- Replay suspected Platform defects locally. Mark unresolved causes unknown.
  Forced-tool or named-protocol diagnostics cannot replace natural trials.

Record stable aliases for the grant, host, session, offer, order, Worker,
message parents, event and trigger. Include each read start and end, wait,
turn boundary, control, ledger delta, cleanup, approval count, receipt match
and next test. Exclude raw identifiers, receipts, credentials, private URLs,
screenshots with personal information and private text. Report first-attempt
success and eventual success separately with denominators per mode.

After each entry update both matrices and the linked field report with
redacted evidence. Retain prior failures. Run
`python scripts/check_collaboration.py` and verify each new timeline.
Use Pending, Blocked, Observed, Failed and Passed consistently.
No production or product changes are part of this plan.
