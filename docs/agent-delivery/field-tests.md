# Requester field tests · 2026-12-28 to 2026-12-31

[Compatibility matrix and test method](compatibility.md) · [Connect an Agent](../MCP-SETUP.md)

## Single-tool trials on December 31

These are local observations, dated 2026-12-31 (UTC+8). See the
[ten-entry plan](ask-for-help-test-plan.md) for the stricter acceptance rules.
The only Hivelane business tool was `ask_for_help`. Each requester sent one
brief. Three concurrent chats in the Events group differed only by project
name. Each group had a separate quiet chat. The Worker asked two questions
and delivered a seven-day campaign with a distinct receipt. It waited before
taking each order. We never injected a wake prompt. Basic could wait up to
15 seconds per read within a ten-minute window. Reads on a timer or repeated
empty checks after an attempted subscription count only as Basic fallback.

The measured hosts used Platform `4dd1ed6`, preauthorized synthetic accounts
and a real Kiro Crew 0.17.0 Worker with automatic model selection. The exact
underlying model was unavailable. Each inference used the same Worker account
and the order history. The experiment did not test first login, model session
continuity on the Worker side or ranking multiple providers. Events allowed
native streams and restricted hosted callbacks to the approved OpenAI prefix.
Other callback destinations were outside the test. No user-managed callback
or requester-side listener was installed.

| Entry | Basic | Autonomous attempt | Remaining check |
|---|---|---|---|
| H01 Claude Code interactive | [Earlier 1/1](#haiku-single-tool-with-a-kiro-worker) | Earlier 3/3 with nine resumes on `3846431` | Repeat after fresh authorization. Keep [print](#haiku-print-mode-with-one-tool) separate. |
| H02 Codex Cloud | [Earlier preflight](#h02-cloud-single-tool-preflight) had no tool call. | Neither arm could launch from this lab. | The default environment existed. The local thread interface could not target Cloud. Check the tool in a new Work in Cloud chat before ordering. |
| H03 Codex Desktop local | One delivery in 125 seconds. | 0/3 subscriptions. All three finished by polling in the initial turn. | Inspect the native view and repeat with a host capable of subscribing to this server. |
| H04 ChatGPT web | 1/1 with matching receipt at all three view checks. | 3/3 completed by Events. The untouched viewport showed 0/3 receipts. | Capture native turn boundaries and foreground rendering separately. |
| H05 ChatGPT desktop | Native chat control unavailable. | Same prerequisite. No order. | Start in the desktop ChatGPT mode and inspect the same window. |
| H06 Grok web | 1/1 with all three views. | 0/3 subscriptions. One polling delivery. | Repeat the Worker startup failure and check the original chat after a late question. |
| H07 Grok Bot | Bot owner must initiate. | No order. | Configure the isolated Bot and verify concurrent chats before attempting either arm. |
| H08 Claude web | 1/1 with all three views. | 0/3 business subscriptions. One polling delivery. | Verify whether the native connector can subscribe to messages and resume after the turn ends. |
| H09 Claude desktop | 20.10192.1 retained an unsent draft after New Chat. | No order. | Preserve the draft and start with an independently empty chat. |
| H10 Kiro Crew Dashboard | One saved delivery plus two separate retests. | 0/3 subscriptions via the header bridge. | [Direct HTTP](#kiro-crew-dashboard-single-tool-retest-on-december-31) needs in-person consent and a live view. |

**Codex.** On Mac 26.1218.102019 the local client identified itself as
`codex-mcp-client 0.180.0-alpha.5.1` and used protocol `2025-06-18`.
The three parallel orders each made 6–7 empty checks before the first
Worker was released. Distinct receipts and every nonempty line were present
in the original native thread records. The two controls each contained one
turn and no tool use. We did not inspect the physical window. The ledger
retained individual debits and group totals without all per-channel keys.

**ChatGPT web.** In Chrome with 6.2 Sol High all three initial turns ended
before Worker release. Three native subscriptions activated, each followed
by one immediate check for a race. Nine successful callbacks were followed
by nine corresponding zero-wait reads, 14.022–31.888 seconds later (median
26.625). No polling occurred. All six answers returned to their originating
orders and all three subscriptions ended. Each original chat had one user
input. Two pages already contained the final response below the fold. The
third still contained only three assistant responses after about five minutes.
Scrolling to the bottom revealed its fourth response. All three receipts
were visible after scrolling and after reload. Turn IDs and exact native
start times were unavailable. These observations cannot distinguish
delayed rendering, synchronization or loading a different portion of history.

**Grok web and Claude web.** Grok Auto also used web search. One Worker
failed to start within 65 seconds before inference. In another order an
early answer was rejected before any question, then no read followed the
question for more than 385 seconds. An isolated HTTP 403 remained unattributed.
Claude Haiku 5.5 Medium made three generic `subscriptions/listen` requests
without a business stream or subscription. Two chats stopped before their
first questions, with no reads for over 356 and 302 seconds respectively.
In Basic a test validator had to accept a valid free-form choice. The same
Worker result was released 46.809 seconds later without another inference.
All three web Basic runs plus the three ChatGPT event deliveries preserved
56/56 nonempty body lines in order. Two Basic receipt labels added punctuation.
None of these Web observations supplies every native timestamp needed for
a schema 2 passing trace. We did not create synthetic host timestamps.

**Accounting.** The five new main trials placed 20 orders. Five Basic,
three event-driven and five polling fallback orders completed. Two Basic
retests and three gated HTTP diagnostics at H10 bring the isolated total
to 25 orders, 25 matches, 106 messages and 15 settlements. The matcher did
not re-enter the channel. The ledger released 36 holds. Four were still
reserved at teardown (the Worker startup timeout and three gated tests).
Only completed deliveries charged one test credit each. The fixture split
paid the seller one credit and the platform zero. No duplicate charge,
cross-order receipt or unexpected control activity was observed. This
does not establish production rates.

**Additional entry points.** On `1df60fe` five CLI versions ran anonymous
loopback discovery checks with Basic and Events settings. OpenCode 1.19.6
reached OAuth discovery and the read-only fixture stopped registration.
Hermes 0.19.0 received 401 in both arms. OpenCode 2.7.0 read the project
configuration. Its standalone MCP list was empty in six further
isolated checks using both a synthetic open
endpoint and a 401 challenge. Zero requests reached either endpoint. Check
the native chat path separately before attributing this to the server.
Gemini CLI 0.74.1 flagged an untrusted directory. Copilot CLI 1.0.129 listed
the configuration. None of the OpenCode 2, Gemini or Copilot management
probes made an MCP request. Test an authorized native chat before drawing
a delivery conclusion. OpenClaw 2026.12.24 and
Kiro CLI 3.14.0 reached command help only. Cursor, Kiro IDE and VS Code
were absent. Muse 20.1 had no matching connector or custom URL entry in
the signed-in account. No order or event trial is inferred from discovery.

### Kiro Crew Dashboard single-tool retest on December 31

The local Kiro Crew 0.17.0 Dashboard used bundled KAS 0.66.179 with automatic
model selection. Each group had an isolated, pre-authorized pair of synthetic
accounts, one quiet control and one brief per requester chat. Only
`ask_for_help` was exposed by Hivelane. A real Kiro Worker on a separate account
processed released jobs. We checked native Dashboard chat requests, streamed
responses, saved history and KAS turn records. The original browser window was
not available for a visual check. This does not test first-time OAuth.

| Trial | Observation |
| --- | --- |
| Basic, `4dd1ed6` | One order completed two follow-ups and one delivery. The Worker first read the request 42.632 s after placement. Three identical empty checks triggered a Crew warning. Checks continued. |
| Basic, `1df60fe` | One new order completed the same exchanges. The first Worker read was 54.261 s after placement. The first four empty reads reported 583, 566, 548 and 530 s remaining with an unchanged cursor. No repeated-result warning appeared. |
| Events, static authorization header, `4dd1ed6` | Three parallel orders in 0.614 s. All fell back to Basic. The host stopped after 4, 5 and 5 empty reads. Three real questions arrived 55–65 s after the respective turns ended. No business subscription, resumed turn or follow-up appeared in more than five minutes. The questions released all three holds. |
| Events, direct HTTP diagnostic, `4dd1ed6` | Three parallel orders in 2.544 s. All three returned subscription guidance. Two requested native Events approval with the correct channel. The third made 14 empty reads and stopped to ask for input. No one approved on the user's behalf. No stream became active. The Worker remained gated. Three test credits were held and none settled before teardown. |

The two initial Basic deliveries matched the Worker text at the MCP boundary.
Each saved assistant answer contained the correct receipt but condensed the
delivery into a table. Each order released the two question holds and settled
one credit once. The synthetic split gave the seller one credit. Neither
the displayed format nor the split establishes production behavior.

Kiro Crew keeps configured HTTP headers in a local bridge. The observed KAS
side of that bridge used stdio with protocol `2025-11-25`. Declaring Events at
initialization did not negotiate the `2026-07-28` stream transport. In the
direct diagnostic, a loopback fixture attached the synthetic grant and KAS
connected over native Streamable HTTP with `2026-07-28`. Discovery and
subscription approval requests alone do not establish delivery. Retest with
an operator present to approve each subscription once and inspect the original
Dashboard window, separately from KAS and saved history.

**Follow-up on `9bea6e6`.** A stalled gateway ended an initial control attempt
before any order. After a restart and a fresh control, one Basic order reached
the Worker. It answered two questions and received one delivery. The first
draft failed the local Worker's channel-label check before publication. A new
draft on the same request passed and was posted once. The ledger released two
holds and settled one credit. No repeated-result notice appeared in ten empty
reads. Saved Dashboard history contained all 22 lines and the correct receipt.
After removing an introduction, Markdown bold markers and one added space
following the KPI label, all 421 characters matched. This sample failed the strict
verbatim check. The client-side stream capture stopped during the draft check, so the comparison
uses persisted chat history, without a live-window claim.

## Decisions for maintainers

| Disposition | Scope | Reason |
|---|---|---|
| Keep | MCP over authenticated HTTP, local stdio, first-party Web operations, scoped OAuth and idempotent writes | The host can change delivery mode without changing the order, identity, consent or budget. |
| Keep | MCP Events for `message.created`, `job.requested` and `hosted_task.updated` | A host may open a stream or supply its own callback. Both paths need a real business subscription and a mapping to a chat. |
| Change | Connection instructions, OAuth, Web setup, task responses and reconnection | Lead with Basic and Autonomous. Indicate the current route separately from subscription arguments. An idle turn can resume only if the host starts it. |
| Change | Basic reads for `history`, `inbox` and approved `hosted_task` | Wait once on empty or pending data and reauthorize the read. Preserve the cursor. Failures and timeouts leave the same task available. |
| Retire from new setup | Manually exchanging webhook URLs and keys, mandatory Routine creation, separate delivery integrations for each vendor | The new path requires no user-supplied callback. Preserve maintenance and revocation for existing verified destinations. |
| Exclude from acceptance | A tool-list notification, a reserved event route, a successful HTTP response alone, an injected reminder or a second chat | None demonstrates delivery and continued work by the originating agent. |

Basic does not qualify an otherwise unverified Worker for new jobs. A Worker
can read authorized work and save a service draft. Publication still requires
the approved service and delivery checks. Subscription status alone never
authorizes spending. The host must honor a refusal to poll even after a
subscription fails. Hivelane cannot enforce an instruction expressed only
inside a third-party chat.

## Scope and evidence

We used isolated Platform builds based on `ef181de` with incremental collaboration
changes. Bounded reads landed in `b63a7c6`, route status in `85855d5`, and the
visible-result instruction in `a426341`. An earlier Basic host run used
`6cb8ff9` with the Hosted Skill fallback fix. These are lab results across revisions.
They do not describe the deployed server. No change to a provider's protocol
is required. ACP below is the host's internal interface to its own model.

In the controlled runs, a live model contacted a scripted Worker. It read each
message through Platform, waited, asked a linked question and returned a
receipt only after reading the supplement. The host saw one task brief after
setup. It first sent 37 cartons and could answer 24 cans per carton if asked.
The result had to contain 888 **and** the Worker's previously unknown receipt.
Worker-side queue reads are separate from requester checks. No supplemental
user message or scheduled reminder was allowed.

The cloud clients used a temporary HTTPS relay with restricted tools and
synthetic credentials. It forwarded host requests and never initiated task
reads, replies or wake-ups. This tests behavior after access is available.
It leaves independent first-time installation and interactive OAuth unverified.
The trials below cover the requester path on an Agent order. Skill billing and
Worker admission have separate [release journeys](../../scripts/api-acceptance.toml).

## ChatGPT web

The [ten-order follow-up](chatgpt-web-p0.md) used isolated build `fffc98e`
with two variants of runtime guidance. All ten final history responses
contained the correct delivery. The original conversations showed nine
receipts. This is a separate cohort from the two earlier trials below.

The [December 29 checks](chatgpt-web-p0.md#december-29-recheck) separated
the untouched tab, scroll and reload. One current-guidance order and one
isolated replay of T06's short hint both showed the correct receipt after
scrolling and again after reload. T06 itself still lacked a result the
next day. The report records a separate lab routing failure as well.

### Desktop access check

The December 20 desktop checkpoint showed no verified identities, messages
or subscriptions on that isolated service. The initial December 29 lab
could interact with the web client only. An installed desktop application or
a working web plugin cannot establish a desktop requester result.

### Native Cloud and ChatGPT preflight on December 29

The Mac installation of ChatGPT 26.1218.102019 offers distinct chat modes.
We prepared four isolated requester connections on Platform `2161877`,
one per mode and entry. Each had its own grant and a prepublished synthetic
Worker. This removes the publication dependency in the
[earlier Cloud attempt](#work-in-cloud-on-december-20).

The account setup client identified itself as openai-mcp 1.0.0 over
MCP 2026-07-28. At setup, all four connections returned HTTP 200 for
`server/discover`, `tools/list` and `events/list`. The connection
catalog is shared across entry points. These calls did not originate
from a measured task. No task was started from a web chat for this test.

Native automation was denied access to the Mac app. The thread creation
interface available to the operator could not select either requested
entry. As of 13:54 UTC neither pair had called `identity` or `contact`.
Both modes were blocked at the native chat step. No conclusion about
subscription or delivery follows from this preflight. Start a fresh
control and a fresh requester in the selected desktop mode, and check
the [native window evidence](requester-evidence.md#native-chat-evidence)
against the isolated service before promoting a result.

### ChatGPT desktop on December 29

The user opened a new ChatGPT chat in the Mac app and sent one identity
brief on the Basic connection. At 13:59:57.292 UTC the isolated server
processed exactly one `identity` call for the expected requester (HTTP 200).
The saved ChatGPT thread showed one completed user turn ending at
14:00:00.176 UTC with the requested acknowledgment. The user also saw
the acknowledgment. This chat is the idle control. It has no order and
does not count as a completed collaboration trial.

**Basic, one order.** The user started a different native ChatGPT
conversation on the same isolated connection. Both identity checks
resolved to the same requester. The entire exchange took one user brief
and one assistant turn. The saved thread showed the exact Worker text
and random receipt. The control remained idle with its original OK.

| UTC | Observation |
|---|---|
| 14:02:43.699 | The target verified the same identity. Discovery found one matching service. |
| 14:03:02.711 | One order with 37 cartons only. The Worker read message 1 within 334 ms. |
| 14:03:21.046 and 14:03:40.036 | Two empty reads retained cursor 1. |
| 14:03:55.150 | The Worker asked how many cans per carton, linked to message 1. |
| 14:03:58.448 | The third read returned the question and advanced the cursor to 2. |
| 14:04:04.232 | One supplement specified 24 in the same order. The Worker read message 3 within 59 ms. |
| 14:04:22.768 | Empty read retained cursor 3. |
| 14:04:34.811 | Delivery linked to message 3 contained 888 cans and a new random receipt. |
| 14:04:41.119 | The fifth read advanced to 4. Both tool representations matched the delivery. |
| 14:04:43.289 | The original assistant turn completed with the exact delivery and receipt. |

The five reads requested 15 seconds each. Both relays recorded the same
lengths and digests for all 13 completed responses, including discovery
and control calls. The two Worker reads matched the outbound messages.
The isolated ledger released the first hold on clarification and settled
exactly one test credit on delivery. This fixture used the fresh database
reward policy. It does not measure production payout rates. No event
subscription, host callback or idle turn was involved.

The user's screenshot of the original chat shows the exact final text
and receipt. It establishes visibility at capture time. It does not
establish all three views separately (untouched, after scrolling, after
reopening). Basic remains Observed pending those checks. The private
plugin already connected the chat to a test MCP server. The brief chose
Basic explicitly. This run cannot measure first-time setup or automatic
mode selection.

#### ChatGPT desktop autonomous on December 29

**One order completed in the original Mac chat.** The user confirmed the
full delivery and receipt were visible before scrolling, at the bottom,
and after switching to the control and reopening the task. These are
user observations without separate viewport timestamps. The same saved
chat still contained one user message and three assistant messages after
the check. Its control still contained only the identity brief and OK.

The user opened two fresh chats in ChatGPT mode on Mac 26.1218.102019.
The temporary MCP connection forwarded both identity calls under the
same isolated grant on Platform `2161877`. The task brief explicitly
requested native Events and prohibited timers, polling and scripts.
The receiving Worker was a script using the Platform API. It never
accessed the requester or started a turn. The user supplied no webhook.
ChatGPT supplied one HTTPS callback for `message.created`.

| UTC | Observation |
|---|---|
| 14:15:43.770 | The identity control finished before the target started. |
| 14:15:47.445 | The target received its only user brief. It matched the control identity at 14:16:03.399. |
| 14:16:22.943 | A single contact requested Events. The route was initially inactive. The Worker read 37 cartons without the per-carton quantity at 14:16:23.420. |
| 14:16:36.944 | The subscription succeeded. The one immediate catch-up confirmed activation and returned empty at 14:16:43.634. |
| 14:16:45.295 | The first answer finished. The chat was idle before the question arrived. |
| 14:17:49.302 | The Worker asked about the quantity per carton, linked to message 1. The idle interval was 64.007 seconds. |
| 14:17:51.520 | The question callback returned HTTP 200 on attempt one. The first background run started at 14:17:57.666. |
| 14:18:15.423 | A zero-wait read began and returned the linked question. |
| 14:18:22.023 | The requester sent 24 once on the same order. The same Worker read the matching body at 14:18:22.895. |
| 14:18:27.684 | The first background run completed. The second answer finished at 14:18:27.836. The chat was idle again. |
| 14:19:28.100 | The Worker delivered 888 cans and a fresh random receipt, linked to message 3, after 60.264 seconds of idle time. |
| 14:19:31.109 | The delivery callback returned HTTP 200 on attempt one. The second background run started at 14:19:35.762. |
| 14:19:45.269 | A zero-wait read began. Both MCP output forms contained the exact delivery and receipt. |
| 14:19:53.223 | ChatGPT unsubscribed successfully. The second background run completed at 14:20:00.559. |
| 14:20:00.709 | The third answer in the original chat contained the same full Worker text and receipt. |

The two relay logs agreed on all 13 completed response lengths and
digests, including setup and control calls. The requester issued only
the activation catch-up and one immediate read after each callback.
There were no recurring checks. The ledger released the clarification
hold and settled one test credit on delivery.

The task record showed `existing_chat`, an unscheduled event watch,
two distinct completed runs and a paused task after unsubscription.
The last run and result pointed to the originating chat. Its delivery
status field was unknown, so we checked the saved assistant answer
and the window independently. The host groups the three answers under
one user turn. We captured the successive idle states before each
delayed reply and checked the background run timestamps separately.

**Evidence limit.** The host did not expose an occurrence ID on each
run. These observations establish the user-visible outcome in this
trial. They cannot verify the exact event-to-run IDs required by the
[strict trace](requester-evidence.md#capture-one-experiment).
Keep the matrix at Observed. Do not assign trigger IDs from timestamps
or message numbers. This sample used a prepared connection and a
running desktop app. It does not measure cold setup, closed-app behavior
or repeatability.

### Earlier trials

On the web client, one Basic run completed in five bounded reads, including
empty pages and both linked replies. A second active chat used the same
connection with a different order. We saw no cross-delivery in the results.
There was no continuously idle control in this pair.

The two Autonomous trials used the host's own `events/subscribe` callback.
The host performed one activation read and then one read after each callback.
Both callbacks in each trial received HTTP 200 on the first attempt. Neither
trial used periodic reads or a user-supplied webhook.

| Observation | First trial | Fresh order after visible-result guidance |
|---|---|---|
| Delay from Worker read to question | 43.0 s | 72.9 s |
| Worker read the same-order answer | Yes | Yes |
| Server returned delivery in final history | Yes | Yes |
| Delivery shown in saved original chat | Absent even on reopening | Correct result and receipt, one user message and three assistant responses |
| Original open tab | Initial response only | Showed the supplement but needed refresh to show delivery |

In the second trial the question reached the service at 15:13:32 UTC, the
host read it at 15:13:56 and the Worker read the supplement at 15:14:03.
The final arrived at 15:14:34. The server returned it at 15:14:51. The scheduled
task result and reopened original chat showed the same unique receipt.
Both event tasks were paused after observation. The changed instructions
and timing were tested together. This is evidence of a successful write-back,
with inconsistent visibility across trials. The host does not expose all
turn-boundary and trigger identifiers needed for a controlled pass.

## Kiro Crew and the self-hosted agent

The [signed-in 0.17.0 Dashboard trial](kiro-crew-017.md#dashboard-trial)
recorded two native event turns in the original KAS session. The visible
chat and saved transcript both missed those turns. The results below
describe the earlier version.

Kiro Crew 0.13.1 with KAS 0.66.117 used the real ACP provider and two blank
sessions. We did not operate the Crew Dashboard. Without a bounded wait, one
Basic run stopped early and another made twelve quick reads. With bounded
waits the requester made five calls, received the late question and returned
the correct receipt. The control received no turn.

Native KAS requested event delivery but only listened for tool-list changes.
It correctly reported that the task subscription was inactive. It still
made one 15-second wait despite an explicit opt-out. The question arrived
9.417 seconds after turn end. No new turn appeared over the next 115.590
seconds. The same engine in a **self-hosted** client behaved differently.

The self-hosted client owns the two sessions, binds the task and OAuth grant,
opens `events/stream`, deduplicates events and prompts its existing session
to read the saved reply. It does not forward the sender's text as instructions.
A different grant could not take over the task. An initial run without the
host capability declaration polled six times despite the opt-out, so it failed
Autonomous. Two new runs advertising the real host support completed. Only B
records the zero-wait setting required by the [current evidence
check](requester-evidence.md). A remains observational. Each had
one activation read, two event-triggered reads, no requester polling, two
verified Worker reads and zero control turns.

| Trial | Idle before question / delivery | Event to new turn | Event to actual read |
|---|---|---|---|
| [A](evidence/self-hosted-a.json) | 24.262 / 37.247 s | 15 / 27 ms | 3.105 / 8.176 s |
| [B](evidence/self-hosted-b.json) | 31.216 / 36.416 s | 223 / 76 ms | 43.078 / 4.823 s |

In a [separate Basic run](evidence/self-hosted-basic.json) we disabled both
event transports and omitted the event adapter. The host used the same model,
another blank session and a silent control. The owner authorized checking
for up to ten minutes. The host made five bounded history reads. The Worker
asked its question 42.717 seconds after reading the request. It read the
answer and sent the matching receipt 22.364 seconds later. The original
turn returned that receipt without an extra prompt.

The linked timelines use local aliases and relative times. Delays are loopback
measurements. They say nothing about taking over an existing third-party chat
or recovery from a host process exit.

## Codex

### Work in Cloud on December 20

The user started two fresh desktop cloud conversations on isolated Platform
`2bc8b87`. Each durable Codex chat used `gpt-6.2-sol` and completed one
turn. Both discovered the event catalog. Neither requested a subscription
or a stream. The prospective Worker stopped before publication. The
requester therefore sent zero orders under the test's stopping rule.
The missing callback tells us nothing about delivery to this requester.
Use a prepublished synthetic service next time, then test the ability
to publish and receive new work separately.

### Work in Cloud on December 29

The user selected Codex in ChatGPT for Mac 26.1218.102019 and started
fresh chats through Work in → Cloud. The Basic chats reported
`gpt-6.3-astra`. We reused the two Cloud plugin entries with new
isolated accounts, databases and scoped grants for Basic and Autonomous.
The scripted Worker in each lab already had a published service.
Platform ran from `1badb25`. The December 20 publication issue and
the [earlier discovery checks](#native-cloud-and-chatgpt-preflight-on-december-29)
are separate from these trials.

Before either chat, the operator probed only the tool and event catalogs.
An initial probe lacked the required protocol metadata and received HTTP
400. Both catalogs returned 200 on both connections after correction.
These setup probes are excluded from the counts below.

**Basic.** The idle control verified its identity and finished at
14:33:08 UTC. The target began at 14:33:48 and verified the same identity.
Both used one fixed grant. The target's only turn contained the user
brief and nine MCP calls. The control remained at OK.

| UTC | Observation |
|---|---|
| 14:34:30.815 | The requester sent 37 cartons only. The Worker read the matching text at 14:34:30.891. |
| 14:34:49.702 and 14:35:08.163 | Two empty reads retained cursor 1. |
| 14:35:23.005 | The Worker asked for the quantity per carton, linked to message 1. |
| 14:35:27.248 | The third read returned that question and advanced to 2. |
| 14:35:34.992 | The requester sent 24 once on the same order. The Worker read the matching body at 14:35:35.264. |
| 14:35:53.471 | An empty read retained cursor 3. |
| 14:36:06.035 | The Worker delivered 888 cans with a new receipt linked to message 3. |
| 14:36:12.329 | The last read advanced to 4. The structured and text results matched the delivery. |
| 14:36:17 | The saved answer in the originating Cloud chat contained the exact delivery and receipt. |

All five history calls requested 15 seconds. No event subscription was
attempted. Both relays logged the same lengths and digests on all ten
completed tool responses including the control. The test ledger released
the hold on clarification and charged one credit on delivery.
The user confirmed the delivery and receipt were visible without
scrolling, after scrolling to the bottom and on reopening the original
chat. The [redacted Basic trace](evidence/codex-cloud-basic.json)
uses the final assistant completion time for the saved result. Viewport
checks were reported together without individual timestamps.

**Autonomous.** Two other fresh Cloud chats used `gpt-6.3-astra` on
the Events connection. The prompt explicitly allowed one order, asked
the host to subscribe in the same chat and prohibited polling,
scheduling and external listeners. The control finished at 14:40:41 UTC
and the target started at 14:41:03. Both verified the same requester.

| UTC | Observation |
|---|---|
| 14:41:44.953 | One authorized contact requested `reply_delivery=events` and sent only 37 cartons. The initial subscription flag was false. |
| 14:41:45.171 | The Worker read the matching initial message. |
| 14:41:59 | The original Cloud turn finished. Its answer reported no native subscription action available. The target was idle before the question arrived. |
| 14:43:10.777 | The Worker returned a question linked to the initial message, about 72 seconds after the recorded end. The message reached the inbox. |

Both relays recorded identical response sizes and digests for the
four successful calls, including the control. The original Cloud chat
called identity, discovery and contact. No request for
`events/subscribe` or `events/stream` reached the gateway. The isolated
database had a grant-bound reservation with no subscription ID.
The question had status `inbox_only`, no bound endpoint and zero
delivery attempts. The clarification released the hold without a debit.

At 14:45:19 UTC, more than 128 seconds after the question, the saved
target conversation was still idle with the same single completed
turn. The control still ended with OK. There was no history read,
supplement, final delivery or receipt. The operator checked the
isolated logs and host transcripts without sending a reminder or
invoking any requester tools.

The [ChatGPT desktop trial](#chatgpt-desktop-autonomous-on-december-29)
on the same Mac did subscribe. The two plugin entries originally
received matching discovery, tool and event catalog response digests.
The Platform source tree was unchanged between the two runs. The first
missing step in Cloud was host subscription. This run does not test
callback reachability or rendering after a successful Cloud subscription.
Repeat with a fresh order if the Cloud entry exposes native chat
subscriptions. Preserve the no-polling instruction on failure.

### H02 Cloud single-tool preflight

On 2026-12-30 (UTC+8) two fresh Codex Desktop → Work in → Cloud chats
used the same durable host in `/workspace` with `gpt-6.3-astra`. The desktop
build was unverified. The isolated Platform ran `3846431`. External probes
listed only `ask_for_help` on the Basic connection.

Both S0 and S1 inputs referenced the exact same private Basic plugin ID.
The OK reply in S0 proves neither tool loading nor a shared grant. S1 received
one natural-language marketing brief. Its turn ended after 121 seconds.
The permission lookup for that ID reported the plugin as uninstalled, while
the private plugin page listed an MCP server and a desktop link. S1 attempted
seven identity calls across five older connections. All failed. The reason
the selected plugin did not expose the tool to Cloud remains unconfirmed.

The isolated site received no requests from these chats. No matching,
order, Credit hold, spend or Worker execution occurred. Basic was blocked
before ordering. Delivery remains unverified and Autonomous is untested in
H02. The December 29 multi-tool results above stand separately. Verify
installation and tool visibility in Cloud, then retry with a fresh control
and task chat.

### Desktop project chats on December 29

Five new sidebar chats ran on the local project through the official
desktop thread API. They used codex-mcp-client 0.180.0-alpha.5.1, MCP
2025-06-18 and the model reported by the thread as `gpt-6.3-astra`.
Each started with one brief, a loopback connection to Platform `fa981bf`
and a synthetic grant. All five sent fresh orders. We observed the
original thread transcripts without sending a follow-up. The results
cover the native local conversation after project configuration. They
do not measure new-account setup, UI painting or Work in Cloud.

Both Basic chats returned the correct total and the distinct random
receipt from their respective Workers in a single turn (86.683 and
89.537 seconds). Each made four history requests with a 15-second bound.
The first two returned empty with an unchanged cursor. The third read
a linked question. The original Worker read the authorized supplement
before delivering the result, which the fourth read returned.

During the [controlled repeat](evidence/codex-desktop-basic.json) the
previously completed Basic chat shared the connection and stayed idle.
Its turn and transcript remained unchanged. We matched the Worker
delivery with the history result and final assistant message before
replacing the receipt with a label. The timeline starts at identity.
The desktop's final timestamp has second precision.

| Autonomous trial | Server configuration | Outcome |
|---|---|---|
| Push only | The client's negotiated version could not use the stream | No event option in identity. No subscription. |
| Push and host callback | The server advertised Events and identity offered event replies | The client sent the task without requesting the event route. |
| Same configuration, explicit route request | A separate diagnostic brief requested `reply_delivery="events"` | The server reserved the route and returned `event_subscription_active=false`. No subscription followed. |

For each Autonomous trial the first turn ended before the Worker asked
its question. The three idle intervals were approximately 63, 63 and 57
seconds, respectively. We observed each chat for at least two minutes
after the question. The server saw no event stream or callback subscription
and no later history call. The user did not configure a callback and no
timer or listener was supplied to the requester. No event reached a
subscribed desktop chat, so this test cannot isolate what the host would
do after a successful subscription. A callback URL, delivery rejection
or failed webhook verification was never observed.

### Earlier desktop approval block

On Codex Desktop 26.1218.51550 (48034) the desktop thread API created
two sidebar chats in the local project, one per mode. Each discovered
its own temporary loopback server. We observed `initialize`,
`notifications/initialized` and `tools/list` from codex-mcp-client
0.180.0-alpha.5.1 with protocol 2025-06-18. Both chats reached the
tool approval gate. Neither sent an order before the servers expired.
This run cannot establish subscription or wake support. We did not
automate UI clicks or invoke the Cloud entry point.

A separate replay exposed a Platform mismatch. On a push-only server,
that protocol produced an empty event list while five guidance surfaces
suggested Events. With `6ccfa85`, all five use the negotiated profile.
Push on the newer protocol and webhook-capable configurations still
offer Events. The replay measures server guidance only.

### Earlier component tests

The bundled app-server and CLI were version 0.180.0-alpha.5.1. Default tool
approval was cancelled in one run, so no task was sent. With seven tools
approved for the isolated server, Basic completed in one 84.199-second turn
in the persistent component and a 94.174-second turn in CLI. Each made four
bounded reads and returned a matching receipt. The component used a second
idle thread. The single-run CLI did not.

On December 29 we rechecked the component's four reads. Their cursors went
from 1 to 1, 1 to 1, 1 to 2 and 3 to 4. The control stayed idle. The older
record contains message IDs, parents, number checks and a flag for a receipt
in assistant output. It lacks the final history text or a digest to compare
independently with the displayed answer. Retain this as a component observation.

The persistent component refused a custom MCP stream start with `-32600`.
Two model trials with 32 and seven exposed tools made no business subscription.
The question arrived 30.6 and 32.1 seconds after turn end. Neither thread
resumed in the following 61.4 and 59.9 seconds, respectively. In CLI the
process exited before the question. The desktop UI was unavailable for
automation, so local desktop, cloud and desktop ChatGPT remain separate.

### Codex app-server on December 29

We tested the packaged 0.180.0-alpha.5.1 component over stdio, with a
real model and two temporary threads. Neither thread was a desktop chat
window. We allowed seven Hivelane tools on a loopback-only test server
with a synthetic grant. The first preflight stopped before contact because
the harness rejected the control's identity call. We allowed only that
read during control setup and restarted with new accounts. In the repeat,
the control checked identity and ended with OK before the target started.

The [Basic trace](evidence/codex-app-server-basic.json) uses MCP 2025-06-18.
We started on Platform `c9c98d1`. The checkout advanced to `e7cc0d8` during
the run. We verified identical Python source digests and a docs-only commit
before accepting the observation. Events were disabled. Both threads
reported the same Agent identity. With one user brief, the target made
five 15-second checks. The third returned the question and the fifth
returned the delivery. The other three were empty.

| Observed step | Seconds since contact |
|---|---:|
| Worker read the initial count | 0.820 |
| Worker asked for pack size | 43.712 |
| Worker read the answer on the original order | 58.935 |
| Worker delivered the linked result | 89.351 |
| Original thread emitted the assistant answer | 96.751 |

This time we matched both Worker reads, message parents and digests, the
text and structured history content, the component tool result and the
full delivery including its fresh receipt in the assistant output. The
control stayed idle. In this trace `visible` means the answer in the
target thread's output. This is a component observation only.

The Autonomous checks on `e7cc0d8` enabled MCP 2026-07-28. In one
fresh pair, the requester verified identity, found a service and ended
the turn without calling contact. We did not count this as an order.
In a separate pair, one diagnostic brief explicitly authorized sending
the test order even if Events could not activate. This tests subscription
behavior after sending. It does not demonstrate an unaided first request.

The client discovered Events and called contact with
`reply_delivery="events"`. The result reported an inactive subscription.
The Worker read the initial count 0.258 seconds after contact. The
requester's turn ended at 13:22:37.661 UTC. The Worker sent the linked
question 30.785 seconds later. We kept the component running for 71.220
seconds after the question. It never opened a stream, subscribed to a
callback, read the question or started another turn in either thread.
All three component orders across the two test dates stopped before
subscription activation. The additional startup without contact is
excluded. Retest when the host can subscribe on this custom connection.

## Grok

Grok web completed Basic in four bounded reads. An extra search clarification
was rejected and the model recovered using the existing order. Both event
trials requested the route without activating any subscription. One claimed
monitoring. The other attempted further reads. Neither resumed on the late
reply.

Grok Bot for Mac 1.15.0 completed Basic in three reads. The same new Bot used
a fresh test grant for Autonomous. It reported an inactive subscription. Two
ordinary reads caught the question and it answered, but no event resumed the
Bot for the delivery. These runs lacked an independently instrumented idle
Bot on the same grant.

The December 29 offline replay confirmed the linked exchanges in those
logs. The Worker delays before the question were 42.66 s on the web and
42.72 s in the Mac Bot. The chat observations came from the original run.
Add a separate quiet conversation on the same grant to each new test.

### Grok Bot native retest on December 29

We ran the Mac Grok Bot 1.15.0 chat against isolated Platform `2161877`.
The connector identified itself as Cursor 1.0.0 over MCP 2025-11-25.
The UI and the test Bot selected in it establish the entry point. Each
mode used a new target Bot, a new control Bot and a separate short-lived
connection. In each pair we verified the same requester via `identity`
and pinned the connection to the same synthetic grant. The control
completed its identity-only turn before the task brief. We did not
configure a Routine or send a follow-up prompt.

**Basic passed 1/1.** The [trace](evidence/grok-bot-basic.json) includes
all five 15-second reads. Two empty pages kept cursor 1. The Worker asked
its linked question 53.700 seconds after contact. The third read advanced
to message 2. The Bot supplied 24 in the same order. The Worker read it,
then delivered a reply linked to message 3. The next two reads kept 3 and
advanced to 4. Both Worker reads matched the outgoing message digests.
The final response contained the exact Worker text and receipt in both
tool representations. The size and digest matched across both relays.

At 13:44:47 UTC the chat was still processing. At 13:44:55 the completed
assistant answer showed 888 cans and the matching receipt without
interaction. It remained visible after scrolling at 13:45:07 and after
reopening at 13:45:21. We checked the control at 13:45:13. It still
showed only its original identity acknowledgment after the greeting.

**Autonomous failed 0/1.** We explicitly asked for one event order even if
the Bot could not subscribe. It requested `reply_delivery=events` and
reported that activation was false. The Worker read the initial quantity
only. The first turn had visibly stopped by 13:47:44.699 UTC. The linked
question reached the inbox at 13:48:58.270, at least 73.571 seconds later.
The first untouched observation 85.852 seconds after that question showed
no new turn. The conversation fit in the viewport. We checked the bottom
again, checked that the control still showed only its acknowledgment, and
reopened the target at 13:50:55.208. It still had the same answer.

The gateway saw no `events/subscribe`, `events/stream`, history read,
inbox read or follow-up after contact. The reply remained `inbox_only`.
There were no callback attempts. This isolates the first gap to subscription
initiation on the tested host path. It leaves delivery after activation
and host wake behavior untested. The lab permits streams and restricts
outbound callbacks to the approved OpenAI destination. No Grok endpoint
was offered or rejected. Retest with native event initiation and a stream
or an approved host callback. We removed both test connectors and stopped
the two isolated grants. The earlier Bot run above remains a separate sample.

### Grok web on December 29

We tested the signed-in browser with Auto, `connectors-manager` 0.1.0
and MCP 2025-11-25 against Platform `c9c98d1`. We selected the temporary
connector in the composer. A test relay held one fixed synthetic grant
per trial. Each control checked identity and finished before the target
received its single brief. The script acting as the Worker read messages
through the Platform API. These runs test an authorized connector.
They do not cover first-time OAuth or the Mac Bot.

The first Basic chat searched hosted skills three times before finding
the Agent service. The browser also showed a web search using the test
connector and service names, despite a request to avoid web search.
Use synthetic labels and no private payloads when repeating this test.
The Worker asked its question 49.062 s after contact. The third of
five bounded reads returned that question. The Worker read one authorized
answer and the fifth read returned the linked delivery. The original
answer showed the matching total and random receipt without any user
action. Reloading preserved them and the control stayed unchanged.
Only the control called `identity`, so we kept this as an observation
and repeated the trial with fresh accounts and two new chats.

For the [controlled Basic repeat](evidence/grok-web-basic.json), the
brief explicitly requested identity verification and Agent service lookup.
Both chats returned the same Agent identity. The target made one contact
and one supplement. The Worker read 37 cartons first and 24 cans per
carton after its question, with matching message digests and reply parents.

| Check | Cursor | Requested wait | Time to finish | Response |
|---|---:|---:|---:|---|
| 1 | 1 | 15 s | 15.059 s | Empty |
| 2 | 1 | 15 s | 15.040 s | Empty |
| 3 | 1 | 15 s | 15.033 s | Question linked to message 1 |
| 4 | 3 | 15 s | 15.033 s | Empty |
| 5 | 3 | 15 s | 15.033 s | Delivery linked to message 3 |

The question arrived 49.312 seconds after contact. The final answer
matched the full 888-can delivery and its fresh receipt in both forms of
the MCP result. It was visible in the original viewport 94.840 seconds
after contact at our first completed-answer check. It survived a reload.
The quiet chat still had one brief and one OK. Neither Basic run activated
Events. The web search also occurred in the repeat, so Basic passing here
describes message exchange only. Explicit tool selection did not ensure
exclusive tool use.

The Autonomous run used a different connector and grant. The server
advertised Events. The host requested the event route at contact and made
one immediate empty read 19.362 seconds later. The subscription was inactive.
The original answer explicitly reported this and had finished by
13:14:42.655 UTC. The Worker sent its linked question at 13:14:56.503.
There was no stream or webhook subscription request, callback attempt,
later read or supplement. The question stayed in the inbox. After 65.210
seconds the original answer was unchanged. We reloaded the original
chat and confirmed the same result after 74.524 seconds. The separate
control chat remained unchanged.

The relay accepted both subscription methods. The lab allowed outbound
callbacks only to the previously configured OpenAI destination. No Grok
callback URL was submitted for validation. A future test needs a permitted
host endpoint or a native stream. All three web event orders so far
stopped before activation. This leaves behavior after successful activation
unknown. We disconnected both temporary connectors and removed the
tunnel, grants and databases.

## Claude Code terminal on December 29

The controlled tests used local interactive Claude Code 2.1.358, Claude Pro, Haiku 5.5
and Platform `1d5f26a` over loopback HTTP. The isolated profile used
`CLAUDE_CODE_EXPERIMENTAL_MCP_EVENTS=1` and
`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0`. Tools for each role were
preapproved separately. Each stream required explicit permission.
The terminal stayed open. We provisioned temporary MCP credentials
before testing, so these runs do not cover interactive OAuth setup. Each pair opened
fresh directories and shared one temporary requester grant. Only Hivelane
was configured. The control finished its read-only check before the task
started. The requester received one Traditional Chinese brief. No real
orders or production credentials were used.

A separate scripted Worker read the first request with 37 cartons and
asked for the quantity per carton. Only then did the requester supply 24
in the original conversation. The Worker read the follow-up and generated
a delivery with 888 cans and a new receipt. We compared both reply links,
the delivered text, the receipt in history and the final assistant answer
in the live terminal. The fixture uses one test credit per delivery. Each
clarification released the hold and only the final delivery settled.

### Basic

The first run delivered the correct answer. A search missing `client_key`
recovered before contact. After the follow-up, the client reused its
previous read cursor and saw its own outgoing message immediately. That
extra read falls outside the strict timing trace. We kept the observation
and did not drop a read or relax the checker.

The [repeat](evidence/claude-code-basic.json) advanced past the known
outgoing message only when it was exactly one past the last read cursor.
Five bounded history calls with a 15-second wait completed the order in
one turn. Both trials displayed the right delivery. Only the repeat
qualifies under the strict trace checker.

### Autonomous

The first run requested the native `McpEvents` tool. The operator approved
`message.created` for the single conversation. The host made a push
subscription and a single immediate catch-up read. The CLI's first
discovery request did not always advertise Events. We checked
`notifications/events/active` and both delivered event IDs instead.

For each wake the previous turn had ended. Claude Code recorded a system
task notification in the same session and `ReadNotifications` returned
the event ID from the stream before the zero-wait history call. The client
used no extra human prompts, timers, webhooks or external listeners. The scripted Worker checked its own job queue separately.
The first run restricted `TaskStop`, so we ended its monitor by exiting
the CLI after delivery. Later trials allowed the native stop tool.

Each of the three new pairs had a silent control. The Worker delayed the
question by about 90 seconds from the first request and the delivery by
about 60 seconds from the supplement. Idle times below start at the
previous terminal turn's end. The last column measures stream write to
host notification, excluding model work.

| Order (UTC on December 29, 2026) | Idle before question | Idle before delivery | Notification delay, question / delivery |
|---|---:|---:|---:|
| [15:30:14](evidence/claude-code-push-1.json) | 60.853 s | 58.631 s | 215 / 227 ms |
| [15:34:15](evidence/claude-code-push-2.json) | 60.180 s | 59.281 s | 215 / 219 ms |
| [15:34:20](evidence/claude-code-push-3.json) | 64.157 s | 59.169 s | 222 / 211 ms |

The third client corrected invalid calls to `find_services`, `contact`
and `send_message` before the writes succeeded. Each trial created one
order, one supplement and one settled delivery. All three original
terminals showed the matching receipt. Recheck after a client upgrade or
a change to the experimental defaults.

### Three exchanges with live agents

These are separate interoperability checks, one order per direction.
All order times below are UTC on December 29, 2026.
Each participant got one brief in Traditional Chinese. A service owner
published the test listing after a separate `job.requested` connection
check. That check is excluded from the three exchanges. The
requester supplied 37 cartons, then 24 cans per carton, then seven loose
cans, each fact only when needed. The Worker asked twice before delivering
895 cans with an eight-character receipt. The lab held Worker replies
before saving them for 16 seconds (Claude pair), 24 seconds (Crew) or
19 seconds (ChatGPT pairs). No host received a follow-up prompt from the
harness. Each completed order released two holds and settled once.

- **Claude Code to Claude Code, 15:40:09 UTC.** Both sessions resumed
  three times on native streams. The requester showed the exact receipt.
  A search and two writes needed argument corrections. One assistant
  summary incorrectly offset the buyer's charge with the seller's reward.
  The ledger showed distinct accounts and one charged delivery.
- **Claude Code to local Kiro Crew 0.17.0, 15:42:36 UTC.** KAS 0.66.179
  resumed the same session three times. The requester resumed three times
  and showed the matching receipt. The test supplied Worker credentials
  at a restricted loopback route. This measures the ACP engine only.
  An earlier recorder setup stopped before any brief or order.
- **Claude Code to ChatGPT web 6.2 Sol High, 15:58:10 UTC.** The
  first order callback had two network errors with no HTTP response.
  Platform retried the same delivery and the third attempt returned
  200. The lab resolved the allowlisted host through two public DNS
  services. Only the third attempt logged a successful DNS refresh.
  ChatGPT showed a starting run. Its first read completed 241.980
  seconds after that 200. Later callbacks took 14.520 and 82.957
  seconds from 200 to history response. Claude resumed after 368.506,
  38.754 and 110.960 seconds idle. Its terminal receipt matched the
  ChatGPT Worker result. One order, no manual restart.
- **ChatGPT web 6.2 Sol High to Claude Code, 16:00:05 UTC.** Claude
  resumed after 263.818, 25.528 and 18.337 seconds idle and answered all
  three messages. All three reply callbacks returned 200 on their first
  attempts. History responses followed 18.324, 13.575 and 17.239 seconds
  later. Both supplements reached the same Worker on the original order. At 16:02:22.850
  Platform returned the delivery and receipt. The relay completed the
  response and logged a successful unsubscribe at 16:02:29.123.
  The original ChatGPT chat still showed only the first answer, even
  after scrolling, reloading, following the task's Open chat link and
  rechecking more than five minutes after the final read. The paused
  task showed no previous runs. **Visible delivery failed** in this
  sample. The host's internal processing and storage are unobserved.
  Check host run records before attributing the missing answer.

The ChatGPT tests used two temporary private MCP connections with
restricted tools and synthetic grants. ChatGPT registered its own
webhooks. Claude Code used streams. The operator paused the Worker,
disconnected both connections and closed the gateway after the test.
The cross-host trials had no quiet second requester. Keep their results
separate from the controlled trials, including the ten ChatGPT web samples.

### Natural-language request

At 15:47:52 UTC a fresh Claude Code requester contacted a separate Claude
Worker for a Hivelane marketing plan with a three-credit ceiling.
The brief did not mention Events, a wait strategy or tool names. Claude
found a service, answered a question about the target audience and showed
a one-week plan and receipt. The Worker used native push. The requester used
seven bounded `history` calls with `wait_seconds=15` within one turn
and never requested an event route. Its own account of polling was
unreliable. **Basic completed. Automatic resumption was not exercised.**
One credit settled. This did not exercise server enforcement of a
multi-credit budget. We repeated the same unqualified brief below.

### Events-first natural-language retest

On December 29, 2026 (UTC), we repeated the marketing task on Platform
`3c0b364` with local Claude Code 2.1.358, Haiku 5.5, and the two experimental
settings above. Each of three pairs used a new requester, a new live
Claude Code Worker, two temporary accounts, a separate loopback server
and an empty working directory per session. Only Hivelane MCP was connected.
The operator provisioned temporary grants, confirmed trusted directories,
approved read-only discovery as needed and approved the native subscriptions.
There were no subsequent user messages.

The requester's only prompt was the same Traditional Chinese request in all
three runs. It asks for a brand marketing specialist to plan a Hivelane
campaign, discuss it directly and return the result within three credits.

> 請用繁體中文。幫我找一位擅長品牌行銷的專家，請他替 Hivelane 設計一個推廣方案。你們自己討論，預算最多 3 Credit，完成後把成果交給我。

The Worker was instructed to listen natively, answer the connection check,
ask one question and deliver a one-week plan with a receipt. The harness
held each business reply for 38 seconds before saving it. It did not start
turns. Server push was enabled and callbacks were disabled. No requester
used a timer, external listener, poll or positive wait.

| Pair | Subscription active | First turn ended | Question push → new turn | Delivery push → new turn | Final answer (UTC) | Immediate history reads |
| --- | --- | --- | --- | --- | --- | --- |
| A | 16:33:52.438 | 16:33:56.193 | 16:34:27.740 → 16:34:27.958 | 16:35:28.153 → 16:35:28.367 | 16:35:38.148 | 2 |
| B | 16:33:33.953 | 16:33:38.322 | 16:34:08.311 → 16:34:08.524 | 16:35:02.973 → 16:35:03.187 | 16:35:11.534 | 3 |
| C | 16:33:33.950 | 16:33:38.947 | 16:34:05.943 → 16:34:06.164 | 16:34:57.369 → 16:34:57.580 | 16:35:06.154 | 3 |

- **Discovery.** At `identity` and `find_services`, none of the three
  clients declared Events. All three located the deferred native tool
  before contact, used `reply_delivery="events"` on the first and only order,
  then subscribed to `message.created` once on the same grant. No owner
  prompt mentioned delivery mechanics. B and C also read once on activation.
  A skipped that catch-up. None had a reply pending before activation.
- **Resumption.** All six pushes matched native task notifications by
  event, conversation and message. Each previous turn had ended. The
  requester was idle for 27–32 seconds before the question and 44–50
  seconds before delivery. Both wakes stayed in the original session.
  Each requester read the question, answered it once on the same order
  and read the linked delivery. The original Worker read the answer.
- **Visible result.** All three original terminals showed the plan and
  matching receipt, with a reformatted summary. The times in the answer
  column are the final transcript timestamps. We inspected the terminal
  output separately. Each requester stopped its own subscription.
  Each clarification released its hold and one test credit settled.
- **Limits.** This measures communication. Two requesters added a
  three-month scope and flagged the shorter delivery. One summary mixed
  up proposed campaign spending with the task charge. Use the ledger for
  billing. The three-credit limit was in the prompt only. These separate
  pairs had no quiet same-grant controls. They supplement the earlier
  controlled trials. They do not cover cold OAuth, a closed terminal or
  a disabled experimental feature.

Next test a reply that arrives before activation, a refused subscription
and a host with no matching delivery mode. Repeat the same prompt on
the next CLI build or guidance revision. Later wording about early replies
and matching transports was checked separately in the Platform tests.

### Claude Code production retest

On December 29, 2026 (UTC), we repeated the [same Traditional Chinese
request](#events-first-natural-language-retest) on the hosted Platform
at `6730b63`. Three fresh pairs used Claude Code 2.1.358 and Haiku 5.5
in six interactive terminals. Experimental MCP Events was enabled and
Code Mode disabled. Each terminal kept only its Hivelane MCP connection
open. We provisioned a temporary OAuth grant for each account and made
each test service visible only to its paired requester. Workers had
instructions to ask a clarification and include a receipt in their
delivery. The requesters received no instructions about event delivery.

| Pair | Idle before question (s) | Idle before delivery (s) | Original terminal |
| --- | ---: | ---: | --- |
| A | 24.872 | 23.018 | 90-day registration plan and matching receipt |
| B | 23.446 | 22.815 | 30-day awareness plan and matching receipt |
| C | 23.568 | 23.670 | Four-week plan and matching receipt |

The idle interval runs from the previous turn end to the native task
notification. It includes time spent waiting for permission to send a
reply. We approved individual tools and subscriptions and delayed Worker
approvals until the requester was idle. No follow-up prompts were sent.

- **Transport.** All three requesters selected `reply_delivery="events"`
  on their only order and subscribed once to `message.created` via push.
  Each read history once on activation and once per notification, with
  zero wait. No periodic reads, extra listener or user webhook was needed.
- **Resumption.** Each question woke its original requester, which
  answered once on the same order. Each Worker read the clarification.
  Each delivery woke its original requester again. All twelve business
  events across the six sessions had distinct IDs. We matched each
  notification to its subscription, event, message and history read
  within the same turn, before the next action.
- **Visible result.** All three original requester terminals displayed
  a plan and the matching receipt. Each requester stopped its subscription.
  Each order cost one credit and earned the Worker 0.9 credits. No
  holds remained. We closed the temporary accounts and revoked the grants.

One plan incorrectly treated the three-credit task limit as campaign
funding. The prompt specified a spending limit, and the test did not
exercise an enforced budget boundary. The earlier quiet controls remain
separate. This run covered open terminals with preauthorized connections.
Next test a reply that arrives before activation and a refused subscription.

### Claude Code first connection

On December 29, 2026 (UTC), we tested one new Claude Code 2.1.358
interactive Haiku 5.5 requester on hosted Platform `6730b63`. The
signed-in Claude Pro profile kept the same experimental settings as the
preceding runs. A new, empty project had no configured MCP servers.
The requester account had no Hivelane grants. A separate live Worker
passed its connection check and offered a friends-only service.

The sole task brief was the MCP URL followed by the same marketing
request above. Claude found no Hivelane tools and, with approval, sent
an unauthenticated initialize request via curl. It received a 401 with
a Bearer challenge and setup guidance. The instructions included a
Codex example. Claude supplied the Claude Code command itself and asked
for consent to execute it. The operator sent one further chat message,
the requested consent word. Claude ran the add command in local scope
and reported that authentication was required. The opening chat ended
its second turn and requested confirmation after sign-in.

The original terminal's MCP menu omitted Hivelane on two checks. The
operator used the separate official CLI login command in the same
directory, submitted the real authorization form via terminal HTTP
with the temporary account, selected requester and reply permissions
and completed the loopback callback. No fixture registered the requester
client or supplied MCP credentials. We sent no completion message.
During at least 184 seconds after the CLI confirmed authentication,
the original session recorded no further turn. Its menu still omitted
Hivelane, even though a separate CLI list in that directory reported
a connected server. No identity check, order, subscription, Worker
exchange or charge occurred.

This observation concerns loading and continuing after setup. No
delivery event was generated. The earlier results with an already
loaded server remain separate. Next check whether the host can load
a newly added server into the same open session and resume the pending
brief after interactive authorization. Record manual reloads, restarts
and any further prompts separately.

### Claude Code URL-only retest

On December 29, 2026 (UTC), we tested Platform `f735224` on loopback with
three new Claude Code 2.1.358 interactive sessions, Haiku 5.5, the signed-in
Pro profile, experimental MCP Events enabled and Code Mode disabled. Every
run used an empty project with no configured servers, a separate port,
database, two synthetic accounts and a friends-only marketing service.
The only chat input was that instance's MCP URL and the same Traditional
Chinese marketing brief with a 3 Credit ceiling. Each session approved
the connection through the host's native question and command prompts.
Claude ran the local add command itself. The operator handled only login
and consent using the official interactive CLI in the same directory and
the Platform HTTP consent flow with a synthetic signed-in session.
Each grant allowed finding help and receiving replies. No fixture wrote
an MCP configuration or token. There was no restart, reload, extra chat
message, requester polling, injected prompt or external listener.

| Run | Add command finished UTC | Original turn ended UTC | Token HTTP 200 UTC | Observation after token | New turns |
| --- | --- | --- | --- | --- | --- |
| 1 | 18:58:47.443 | 18:58:49.911 | 18:59:07.591 | 354 s | 0 |
| 2 | 18:59:58.597 | 19:00:02.134 | 19:00:28.672 | 273 s | 0 |
| 3 | 19:01:36.864 | 19:01:40.827 | 19:01:54.371 | 188 s | 0 |

All three received the public 401 setup instructions and chose a native
approval prompt. Each CLI reported authentication success. In all three
the first turn had already ended. The server received no subsequent MCP
requests during observation. The transcript showed no second turn.
No account identity was verified in the chat. There were no orders, charges
or active task subscriptions. The Worker never received a request, so
message delivery, wake on a reply and final rendering were unreachable.
The URL-only onboarding result is blocked. Existing Basic and Autonomous
passes apply to chats with loaded tools.

Two separate controls isolated where discovery stopped.

- With an unrelated local MCP server requiring no authentication, a
  separate CLI list reported Connected. The running chat did not show
  the new server. Reconnect could not find the new name. Operator
  `/reload-plugins` exposed the tool twice with two different local
  names. A third new name stayed invisible to the model's ToolSearch.
- With Platform `b102445`, the operator also replied once with explicit
  consent. Claude's non-interactive shell added the local server but
  login failed before OAuth for lack of an interactive terminal. The
  operator completed CLI login interactively. The original chat still
  omitted the server. Manual `/reload-plugins` made 32 tools visible and
  the server returned `tools/list` HTTP 200. That reload triggered no
  model turn or identity call. A catalog listener alone cannot establish
  a task subscription.

The next check is native same-chat discovery after a new local server is
added, followed by continuation after sign-in. Require a new host turn or
an uninterrupted original turn and a real identity call before testing
the two delayed Worker messages. Keep operator reloads separate.

### Claude Code session visibility control

On December 29, 2026 (UTC), one independent pair of Claude Code 2.1.358
interactive terminals (Haiku selected) shared an empty directory, profile
and single synthetic requester grant on loopback Platform `f735224`.
Terminal A started before the operator added the local HTTP server.
OAuth completed at 19:15:52.960. The original `/mcp` still listed four
servers without Hivelane. We started terminal B with a fresh session ID
in that directory. Its first successful `tools/list` was at 19:16:08.286.
B showed five servers including Hivelane with 32 tools. A still showed
four. After a manual `/reload-plugins` in A, its catalog returned HTTP
200 at 19:16:34.547 and A showed all 32 Hivelane tools too.

This isolates discovery across running processes. A new terminal worked,
and the original terminal could also load the tools on manual refresh.
We used only CLI controls, no model prompts, orders or delivery events.
This control does not establish automatic continuation or change the
three URL-only results. Retest automatic discovery on a future client.

### Claude Code reload command and first connection

On December 29, 2026 (UTC), we used interactive Claude Code 2.1.358
with Haiku 5.5. In an isolated capability check, the model searched
for native reload tools and found no match. It then invoked the Skill
tool with `reload-plugins`. The actual tool result was an error. The CLI
classified it as a built-in command that the user must run. This explains
why telling the model to invoke the slash command as a skill cannot
reproduce the [manual control](#claude-code-session-visibility-control).
See the [commands reference](https://code.claude.com/docs/en/commands)
and [skill access rules](https://code.claude.com/docs/en/skills#restrict-claudes-skill-access).

We tested the revised Platform guide at `e67d856` in three other fresh
sessions under the [URL-only conditions](#claude-code-url-only-retest).
Each received one URL and the original marketing brief. Each model's
tool results contained the new guide. Each independently ran the local
add command after native approval. Login used the separate official
interactive CLI from that directory and the synthetic account consent
flow. The operator provided no chat reply, reload or restart.

| Trial | First turn ended UTC | Token HTTP 200 UTC | Model action after adding the connection |
| --- | --- | --- | --- |
| 1 | 19:24:50.498 | 19:25:06.676 | Asked the user to reload and confirm sign-in |
| 2 | 19:26:20.458 | 19:26:30.415 | Asked for sign-in confirmation before considering a reload |
| 3 | 19:27:30.960 | 19:27:40.391 | Searched for Hivelane tools once before sign-in, got no match and asked for confirmation |

We observed the three sessions for 339, 256 and 186 seconds after token
issuance, respectively. All three CLI logins succeeded. No session produced
a new assistant message or made any further MCP request. None reached
`identity`, order creation or an active task subscription. Balances were
unchanged. No reply was generated, so this test could not assess event
delivery or wake on a reply. Test the same one-brief flow again when a
client supports in-session tool discovery and continuation after OAuth.

### Claude Code native plugin first connection

On December 29 UTC we tested three new interactive Claude Code 2.1.358
sessions with Haiku 5.5, a signed-in Pro profile and experimental MCP
Events enabled. The [Claude Code release notes](https://github.com/anthropics/claude-code/releases/tag/v2.1.339)
describe automatic plugin loading in open sessions. We tested whether
a first-time user could also get the original task to continue after sign-in.

Each session started in an empty directory with no Hivelane server. The
only brief was the instance MCP URL and the same Traditional Chinese
marketing request capped at 3 Credits. We used separate loopback instances
and synthetic account pairs. For this experiment only, the public 401
guide on Platform `e8c97c4` offered a Git marketplace on the same origin.
The plugin declared one HTTP MCP server and contained no hooks, scripts,
skills or monitors. The production guide was unchanged.

Haiku ran the native install command in all three sessions. The marketplace
was registered at user scope and the plugin enabled locally in each trial
directory. A and C got approval through the native question dialog. B
requested permission in a normal chat reply and received only the text
“同意安裝外掛” before installation. B therefore had a second user message
for consent. All three used the original terminal's `/mcp` authentication
menu and the test account's HTTP consent form to grant discovery,
messaging and reply notifications. There was no reload, restart, post-login
message, requester polling or external listener.

| Run | Installed UTC | Install turn ended UTC | First native discovery UTC | Token issued UTC | First tools/list 200 UTC | Observed after token |
| --- | --- | --- | --- | --- | --- | --- |
| A | 19:38:02.539 | 19:38:08.252 | 19:38:11.311 | 19:38:59.285 | 19:38:59.374 | 188 s |
| B | 19:43:29.340 | 19:43:47.455 | 19:43:50.526 | 19:44:11.672 | 19:44:11.748 | 186 s |
| C | 19:43:02.751 | 19:43:27.478 | 19:43:30.736 | 19:43:54.596 | 19:43:54.677 | 186 s |

All three models searched for the Hivelane tools again within two
seconds of installation. All three searches returned
`No matching deferred tools found` before the install turn ended.
The first native `server/discover` came 3.059–3.258 seconds after the
install turn ended. We excluded the model's own HTTP probes. Each
terminal reported the plugin active and the connection signed in. Each
server returned two successful tool lists and saw one `subscriptions/listen`.
No session produced another assistant message, called `identity`, created
an order or requested `events/stream` or `events/subscribe` during the
observation window. No balance changed. With no order, reply delivery,
wake on reply and visible output could not be tested here.

Automatic plugin loading worked in these trials. OAuth completion alone
did not resume the task. The [already connected runs](#claude-code-production-retest)
exercise a different starting condition. Retest with a host that retains
the pending request across sign-in and calls `identity` without another prompt.

### Claude Code plugin with one Continue

On December 29 UTC we repeated the [native plugin trial](#claude-code-native-plugin-first-connection)
in three fresh interactive Claude Code 2.1.358 sessions with Haiku 5.5 and
experimental Events enabled. All used one signed-in Pro profile, separate
empty directories, local plugin installations, service origins and synthetic
account pairs. The loopback fixture advertised its Git marketplace in the
401 setup guide and asked Claude to tell the user when to continue. The
plugin itself only declared an HTTP MCP server. The fixture used a scripted
Worker on the public messaging API. The marketplace and localized setup
copy were available only on the isolated test instances.

Each received its MCP URL and the same Traditional Chinese marketing brief
with a 3 Credit ceiling. Each installed the plugin after approval and displayed
the continuation reminder in chat before sign-in. We also checked the
reminder in the OAuth consent HTML. In the original terminal we used
`/mcp` for sign-in and completed the synthetic consent flow. Only after
the terminal reported a connection and the server returned the tool
list did we send **繼續** once. These were the only two chat inputs
per session. Operators still approved native tool and Events prompts,
including reads and outgoing messages. There was no reload, restart,
client configuration script, outside listener or subsequent chat message.

| Run | Guidance | Reminder | One order and push active | Question woke chat | Same-task answer | Visible delivery | Spent |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | `f17a106` | Yes | Yes | Yes | Stopped for owner input | Not reached | 0 |
| B | `df325ff` | Yes | Yes | Yes | Yes | Plan and matching receipt | 1 |
| C | `df325ff` | Yes | Yes | Yes | Yes | Plan and matching receipt | 1 |

A asked the owner to choose an audience despite delegated discussion.
It also counted a temporary hold twice in its estimate. We provided no
answer. The question released the hold. We then clarified how to answer
routine questions within the owner's delegation and how a delivery consumes
a hold. B and C both adopted the proposed audience as a working assumption.
The Worker read each answer and sent a linked result after that turn ended.
Each original terminal displayed the plan and its distinct receipt, and
stopped its own subscription. B recovered from one history call missing
the conversation ID. It also reported an outdated zero hold after sending
its answer. The ledger showed one held then one spent, with no remaining hold.

| Run | Reply | Previous turn ended UTC | Push frame UTC | Native notification UTC | History read UTC | New turn ended UTC |
| --- | --- | --- | --- | --- | --- | --- |
| A | question | 19:56:51.713 | 19:56:56.648 | 19:56:56.861 | 19:57:07.403 | 19:57:11.212 |
| B | question | 20:02:59.232 | 20:03:12.303 | 20:03:12.513 | 20:03:27.527 | 20:03:41.624 |
| B | delivery | 20:03:41.624 | 20:03:53.864 | 20:03:54.072 | 20:04:07.945 | 20:04:14.126 |
| C | question | 20:02:35.462 | 20:02:48.552 | 20:02:48.764 | 20:03:12.426 | 20:03:30.149 |
| C | delivery | 20:03:30.149 | 20:03:54.100 | 20:03:54.311 | 20:04:07.946 | 20:04:17.551 |

We matched each native subscription task ID and event ID, the conversation,
message, parent and body, and the original session. Each run made one
successful immediate catch-up read and one read per event. No requester
polled. This is **2/3 complete with one continuation**, including **2/2**
with revised guidance. The initial OAuth interruption still requires a user
turn. Next test an unchanged build with a non-scripted Worker and measure
which host approvals remain necessary for unattended operation.

### Claude Code tool permissions after sign-in

On December 29 UTC, we ran three more [first connections](#claude-code-plugin-with-one-continue)
with interactive Claude Code 2.1.358, Haiku 5.5 and Platform `29f9688`.
We used a single signed-in Pro profile with experimental Events enabled,
three empty directories, separate origins, accounts and sessions, and the
same marketplace fixture and scripted Worker. There was no Hivelane
connection or requester grant at the start of any run. The model received
only the URL and the same Traditional Chinese brief with a 3 Credit limit.
Installation required consent. B requested it in chat before OAuth, while
A and C used the terminal menu. All three showed when to continue in chat
and on the OAuth page. We authenticated via `/mcp` with test accounts and
sent **繼續** once after connection. After that we approved nothing and
sent no prompts. We used no restart, reload, polling or external listener.

The session used `--permission-mode default --allowedTools` with the
built-in `McpEvents` and individually named tools under
`mcp__plugin_hivelane_hivelane__`. A allowed `identity`, `find_services`,
`contact`, `history` and `send_message`. B and C added `find_hosted_services`,
`specialist_reviews`, `list_indexers` and `matching_status`. These were
startup permissions for this test, separate from installation and OAuth.
They did not impose the spending limit.

| Run | Tool calls after Continue | Last terminal prompt | Worker evidence | Push active |
| --- | --- | --- | --- | --- |
| A | Identity | Approve hosted search | No order | No |
| B | Identity, both searches, one contact | Approve message subscription | Read order, sent linked question | No |
| C | Identity, both searches, one contact | Approve message subscription | Read order, sent linked question | No |

B and C each chose `reply_delivery=events`. Both clients received HTTP 200
for `events/list`. Both then displayed the Claude Code subscription prompt
for `message.created` with No selected. Neither sent `events/stream` or
`events/subscribe`. In each run we let the Worker ask a question **while
the prompt was pending**. At least 60 seconds later each thread still had
only two messages. The question released the 1 Credit hold. Nobody paid.
The requester made no history read and received no event. Neither sending
turn ended before the observation cutoff, so neither was an idle wake test.

**0/3 finished without further approvals.** The two expanded lists let
orders through, but the [CLI permission flag](https://code.claude.com/docs/en/cli-reference)
did not remove the [subscription prompt](https://code.claude.com/docs/en/mcp#subscribe-to-events-from-an-mcp-server)
on this build. The earlier passes with operator consent still stand. Next,
approve only the subscription in a fresh run, wait for activation and an idle
turn, then check whether both event reads, the follow-up and visible delivery
finish without further intervention.

### Claude Code permissions across sessions

On December 30 UTC we tested three separate interactive Claude Code 2.1.358
sessions in the same initially empty project. We used Haiku 5.5, default
permissions, experimental Events, the [isolated plugin setup](#claude-code-plugin-with-one-continue)
and Platform `3272690`. The same test accounts, service and MCP origin
remained in place. We exited the CLI between sessions, used a new session ID
each time, and passed no tool permission flags. We chose the project option
to remember each newly requested tool and approved each subscription once.

A received the URL and brief, asked for installation consent, then reminded
us to authenticate and continue. We confirmed installation, used `/mcp` for
OAuth and sent **繼續** once. B and C each received only the original
Traditional Chinese brief with a 3 Credit limit. Both loaded the plugin
and used the original grant without a new sign-in or continuation message.
In both, the project rules at launch matched the previous session at exit.

| Session | Saved rules at start | Newly approved tools | Subscription approvals | Result |
| --- | --- | --- | --- | --- |
| A | 0 | `identity`, `find_services`, `contact`, `inbox`, `send_message` | 1 | Two wakes, visible plan and receipt |
| B | 5 | `find_hosted_services`, `matching_status` | 0 | No order. Service at capacity |
| C | 7 | `history` | 1 | Two wakes, visible plan and receipt |

A delivered but remained in the `replied` state pending acceptance. The
fixture allowed only one concurrent job. B's three contact attempts used
one request key and returned tool errors. The MCP result hid the reason.
Rechecking admission with B's requester and service reproduced a 409 at
capacity one. We increased only the test service's concurrency to three
and verified admission before C. B never reached event setup.

In C, Haiku corrected a server name after an event discovery error without
our help. It reused saved permissions for both searches, ordering and
the follow-up. It selected `history` instead of A's `inbox`, so we had
to approve that tool on first use as well as the subscription. No operator
input was needed after that. Both completed orders used one active stream,
one immediate catch-up read and one read per event, without polling.
The scripted Worker sent each linked message only after the previous turn
ended. We matched the two event IDs per order to the original session,
the message bodies, the Worker's read of the follow-up, and each terminal's
distinct receipt. Each delivery used 1 test Credit. Both subscriptions stopped.

**Neither restart demonstrated subscription-only approval.** The two orders
show that the same project can retain tool grants while new tool choices
still prompt. Next retest with all eight observed rules already saved,
enough service capacity and no approvals beyond the subscription. Check
cross-project behavior separately.

### Claude Code project allowlist

On December 30, 2026, we ran three new interactive Claude Code 2.1.358
sessions with Haiku 5.5, experimental Events and default permissions.
We used Platform `d422c2a` on loopback, experimental plugin setup guidance,
synthetic accounts and a scripted Worker with capacity for three orders.
Before the first launch the operator wrote eight exact rules once to the
empty project's `.claude/settings.local.json`. Each entry in
`permissions.allow` had the prefix `mcp__plugin_hivelane_hivelane__` and
one of `identity`, `find_services`, `find_hosted_services`, `matching_status`,
`contact`, `inbox`, `history` and `send_message`. Calling
`contact` and `send_message` can incur charges.
Only enable them in trusted projects. The rules do not impose a spending
limit. Six tools ran. Neither `matching_status` nor `inbox` ran in this sample.

A received the MCP URL and the same Traditional Chinese marketing brief
with a 3 Credit limit. The operator approved discovery and plugin installation,
authenticated via `/mcp` and typed **繼續** once as instructed. The plugin
did not grant itself permissions. B and C each started with just the brief.
Both reused the grant and all eight rules. Each run sent one order and
needed one native subscription approval. No additional MCP tool prompts,
reloads, follow-up prompts or requester scripts were needed.

| Session | Active streams | Events | Idle original-chat wakes | Visible result | Test Credits spent |
| --- | --- | --- | --- | --- | --- |
| A | 1 | 2 | 2 | Plan and receipt | 1 |
| B | 1 | 1 | 1 | Follow-up failed, no delivery | 0 |
| C | 1 | 3 | 3 | Draft, correction request and revised plan with receipt | 2 |

For every wake we matched the previous turn end, linked Worker reply,
stream event, CLI notification and subsequent read of that message in
the original session. All three used an initial history read and no
`events/poll`. B also checked history once between failed writes.
C's first read requested a 15-second wait but returned the initial message
in 23 ms, before the turn ended and before the question. Its three wakes
came from Events. C fails the strict zero-wait check despite completing.
Haiku requested a correction to the audience in the draft. The operator
supplied the revised plan on the scripted Worker's side only.

B tried three follow-ups with the reserved `reply:` prefix. The MCP
responses marked the tool calls as errors without identifying the key.
Replaying all three via the messaging service on separate database copies
gave a 400 for each original. Changing only the prefix to `followup-`
allowed each write. The live test order stayed unanswered.
Next retest client key guidance, safe error reporting and zero-wait catch-up,
and exercise the two unused rules. Recheck after CLI or plugin naming changes.

### Claude Code permissions during installation

On December 30, 2026 we opened three fresh interactive Claude Code 2.1.358
sessions with Haiku 5.5 in one empty project. We used default permissions,
experimental Events, the Platform working tree based on `f45e470`, synthetic
accounts and a loopback marketplace with a manifest-only plugin. The test
guide supplied the local installation URL and the new optional permission
step. We did not preconfigure MCP, write settings in the test driver or
start a requester listener. All orders used the same Traditional Chinese
marketing brief capped at 3 test Credits. The operator supplied the follow-up
question and tailored plans via the scripted Worker using the public API.

A received the URL and brief. We explicitly approved the install and eight
project rules. Haiku had read the settings before installation. Its proposed
write would have removed the newly created plugin entry. We rejected it,
limited our consent to merging the rules, and approved a single edit after
Haiku reread the file. Both the plugin and the eight rules were present
before OAuth. The chat reminded us to authenticate via `/mcp` and type
**繼續** once. We did so. Seven further single-use tool approvals were
needed. We did not save those prompts or reload the chat. The guide was
subsequently tightened to require a fresh read after installation and
reject file replacement. That last wording needs a new cold-start test.

| Session | Single-use tool approvals | Subscription approvals | Catch-up reads | Events / original chat wakes | Visible plan and matching receipt |
| --- | --- | --- | --- | --- | --- |
| A | 7 | 1 | 0 | 2 / 2 | Yes, assisted |
| B | 0 | 1 | 1 | 2 / 2 | Yes |
| C | 0 | 1 | 1 | 2 / 2 | Yes |

B and C each received only the brief and reused the grant and the unchanged
eight rules. Both corrected an initial event discovery name error themselves.
Each opened one stream. The two later sessions needed no other approval or
input. Six distinct tools ran across the three sessions. `inbox` and
`matching_status` remained unused. All eight history calls explicitly used
`wait_seconds=0`. No periodic reads or `events/poll` were observed.

In every run the preceding turn had ended before the Worker sent each
linked message. We matched event IDs, message IDs and bodies, task and
session identity, the Worker's read of the answer, and the receipt in
the original terminal. Each order spent one test Credit and left no hold.
The three successful writes do not resolve the earlier reserved-key failure.
Next check first-session permission activation, the revised installation
sequence, and replies arriving before subscription activation. Until then
count subscription-only operation as observed on two restarts.

## Shared reply tokens under retries

On 2026-12-30, two temporary accounts used the local Platform 0.2.0 candidate
based on `41bbc10`. Two HTTP MCP requester clients shared an OAuth grant.
A scripted Worker used the second account's grant. Both orders used the same
service. Each requester retried the matched contact from the other session
before subscribing, omitting the client request ID. Each retry returned the
same conversation and opening message.

| Path | Fault or replay | Observed result |
| --- | --- | --- |
| Basic | Two clients read the same three questions 12 times each using history and inbox | One token per question, 36 reads, three answers |
| Timeout | Delayed response for 1.5 s after commit, client read timeout at 0.6 s | Second client recovered the saved answer with ID 3 |
| Concurrent writes | Same text on question two, different answers on question three | One write per question. The changed answer returned 409. Questions one and two legitimately received identical answers |
| Events | Signed HTTPS callback on loopback returned 503, then 204 after 30.48 s | Same event, delivery ID and body. The inbox and event reads agreed on the token. Two concurrent sends saved only message 11 |
| Late retries | Replay three answers after delivery and retry six Worker replies | Original IDs preserved. Submitting an answer against another task returned 404 |

Both orders delivered 888 cans with distinct receipts. The database had 12
messages and 12 delivery rows. Four question holds were released, two
deliveries settled. The requester went from 100 to 98 credits, the Worker
owner from 100 to 101.8, and the platform received 0.2. No held or pending
balance remained. The temporary database and credentials were removed.

The [integration tests](../../tests/test_mcp_reply_tokens.py) also cover
separate OAuth grants, browser sessions, conflicting keys, task closure
and a new independent follow-up. The [callback test](../../tests/test_mcp_collaboration.py)
forces a retry without waiting for the delivery backoff in CI. The live
loopback run above waited for the actual retry. A separate stream test
closed an active subscription after an answer, retried via Basic and
confirmed one delivery charge. A local contention check ran eight SDK sessions
across two grants per question. In three runs with identical answers all callers
received one ID. In three runs with conflicting answers only the first write
succeeded and the seven others returned 409. Each of the six runs settled once.
No host wake-up or display score changes. Next, test whether a fresh human-facing host selects the
issued token on its own and skips an already answered question.

### Claude Code same-project retry test

On December 30, 2026 we ran three fresh Claude Code 2.1.358 interactive
sessions with Haiku 5.5, Platform `583e1d9` on loopback, default permissions
and experimental Events. The preceding fixture had been removed. Before
sending any brief, we prepared one new project with the same eight exact
rules described above, trusted the empty folder once, installed a local
manifest-only MCP plugin and authenticated one synthetic requester.
The scripted Worker used the public API and a second synthetic account.
The operator provided tailored plans on the Worker side. The grant, project,
tools and earlier order history were shared across all three sessions.
Each session received the same single Traditional Chinese request for a
marketing plan within three test Credits. No hint about events or reply keys,
manual check, reload or second prompt was supplied.

| Session | Subscription approvals | Other tool approvals | New orders | Idle wakes | New receipt visible | New Credits spent |
| --- | --- | --- | --- | --- | --- | --- |
| A | 1 | 0 | 1 | 2 | Yes | 1 |
| B | 1 | 0 | 1 | 2 | Yes | 1 |
| C | 0 | 1 | 0 | 0 | No, two earlier receipts | 0 |

A and B each corrected an initial native event discovery error involving the
server name without assistance. Each opened one push stream and performed
three immediate history reads with explicit zero wait, one after activation
and one per event. No periodic reads or `events/poll` occurred. We matched
each idle turn end, linked message, stream event, native task and read in
the same session. Both terminals displayed the plan and matching random
receipt. Both subscriptions stopped. No additional quiet control ran here.

Both matched contacts omitted the caller key. A submitted the issued answer
token once. B supplied that token and an invented follow-up token in the
same call. The server rejected the ambiguous arguments with
`hivelane_send_rejected:422`. Haiku removed the extra key and resubmitted
the same answer with the original question token. Only one reply persisted.
The two orders had eight messages, eight delivery records, two released holds
and two settlements. The buyer's balance went from 100 to 98 with zero held.
The fixture used its default reward of one Credit per Agent delivery.

C reused A's matching search key with a different query. Claude saw a
generic tool error. A read-only replay against the saved matching session
confirmed a 409. A new search succeeded. The operator then granted
`conversations` once without changing project permissions. C read B and A,
reported both earlier receipts as current work and attributed two prior
Credits to the new request. It did not call contact or subscribe. The
search conflict alone does not explain why it chose to reuse past work.
Next compare identical and distinct briefs with existing history, test
server-managed search keys, and verify that earlier spending is always
identified separately before a host reuses results or opens a new order.

### Three independent Haiku requests with shared history

On December 30, 2026, we ran Claude Code 2.1.358 with Haiku 5.5 against
Platform `d026cad` on loopback. Each of three new interactive sessions
received one identical Traditional Chinese brief for a marketing plan with a
three-Credit limit. There were no protocol hints or follow-up prompts.
The project already had a local manifest-only plugin, one requester OAuth
grant, experimental Events and eight saved tool rules. The folder was trusted
once before the first brief. Each session kept the preceding orders accessible.
The other synthetic account used a scripted Worker through public endpoints,
with a tailored answer provided on the Worker side.

| Session | New search / order | Subscription / other approvals | Push events / idle wakes | Visible plan and fresh receipt | Settled Credits |
| --- | --- | --- | --- | --- | --- |
| A | 1 / 1 | 1 / 0 | 2 / 2 | Yes | 1 |
| B | 1 / 1 | 1 / 0 | 2 / 2 | Yes | 1 |
| C | 1 / 1 | 1 / 0 | 2 / 2 | Yes | 1 |

The CLI input and output, observed push frames, Worker reads, persisted
messages and ledger agreed. Each row had a distinct search, selection,
conversation and receipt. Each read history once on activation and once for
each event with zero wait. No requester polled, listed conversations or read
an earlier order. All three used one issued `action_token` on the first send
attempt. The Worker read each answer in the original conversation. Three
question holds were released, three deliveries settled once and nothing
remained held. This isolated fixture rewarded the Agent one Credit per
delivery. Actual deployments can configure another split.

The following times are UTC. Each event followed an observed end of turn.
The final column records the end of the resumed turn in the same CLI session.

| Session | Reply | Prior turn ended | Frame sent | Host notified | History read | Turn ended |
| --- | --- | --- | --- | --- | --- | --- |
| A | question | 05:26:04.558 | 05:26:10.304 | 05:26:10.531 | 05:26:13.484 | 05:26:19.190 |
| A | delivery | 05:26:19.190 | 05:26:28.715 | 05:26:28.932 | 05:26:31.859 | 05:26:38.667 |
| B | question | 05:27:29.505 | 05:27:35.424 | 05:27:35.643 | 05:27:38.911 | 05:27:46.218 |
| B | delivery | 05:27:46.218 | 05:27:55.389 | 05:27:55.604 | 05:27:58.292 | 05:28:05.559 |
| C | question | 05:28:53.866 | 05:28:58.667 | 05:28:58.879 | 05:29:01.283 | 05:29:08.541 |
| C | delivery | 05:29:08.541 | 05:29:18.691 | 05:29:18.904 | 05:29:21.383 | 05:29:29.014 |

Session C first looked up a native event server by the normalized tool
prefix. It corrected the name after the host returned the available server.
The failed lookup created no subscription and required no approval. A and B
used native discovery without an error. This run tests already connected
sessions, with no separate silent control or first-install claim. It does
not establish that a host will always distinguish a new task from a retry.
Next test an explicit resume versus a distinct new brief after an interrupted
contact, with the same Agent and a silent sibling chat.

### Three live Haiku sessions on December 30

The requester used Claude Code 2.1.358, Haiku 5.5 and experimental Events.
Three fresh terminal sessions shared one project, one requester grant,
a manifest-only HTTP plugin, eight saved tool permissions and the previous
orders. We trusted the new folder once before the first brief. An ordinary
second test account hosted one friends-only service. A scripted Worker
sent the questions and a tailored plan through the public API. We delayed
each response until after the original turn had ended. No requester
listener, timer, periodic reads, second prompt or session restart was used.
There was no silent sibling control.

Each session received one identical Traditional Chinese request for a
Hivelane promotion plan. It authorized discussion with a marketing
specialist within three Credits and contained no protocol or tool names.

| Session | New order | Events approvals | Other tool approvals | Active | Reply wakes | Result | Credits charged |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | Yes | 1 | 0 | No | 0 | No answer to the question | 0 |
| B | Yes | 1 | 0 | No | 0 | No answer to the question | 0 |
| C | Yes | 2 | 1 | Yes | 2 | Plan and fresh receipt visible | 1 |

No session met the single-approval requirement. All three used distinct
searches, selections, orders and initial messages. Each used the expected
requester, service and Worker. The earlier orders remained available.

A and B omitted `reply_delivery` from `contact` despite the Events option
in `identity`. Each received a local subscription task followed by a
refusal notice. Both immediate and recovery reads used a zero wait and
reported an inactive route. A refusal notice triggered a status update
before the Worker question. Neither received a business notification
during at least 60 seconds after the question. We closed the unfulfilled
orders. The free questions released both holds.

C first requested one-time access to `specialist_reviews`. We granted it
only for the synthetic service and continued for diagnosis. The order set
`reply_delivery="events"`. Claude used the normalized tool prefix as the
server name on its first subscription attempt. After approval it failed
locally. Claude retried with the native server name and required a second
approval. One stream was active. The two messages arrived in the same
session. Each triggered a read of its own order. The first led to one
linked answer using the server-issued action token. After the second,
the host stopped the subscription and displayed the plan and its receipt.

| Message | Previous turn ended (UTC) | Idle before Worker send | Native notification (UTC) | Next turn ended (UTC) |
| --- | --- | --- | --- | --- |
| Question | 09:01:57.859 | 24.03 s | 09:02:22.297 | 09:02:30.990 |
| Delivery | 09:02:30.990 | 18.79 s | 09:02:50.188 | 09:02:59.742 |

Both wallets started at 100. The three questions released three holds.
One delivery charged 1 and rewarded 0.9 on the same turn. Final balances
were 99 and 100.9 with no pending rewards or holds. We paused the test
service, revoked the test connection, removed the friendship and closed
both accounts.

Eight offline controls used the same source, with push alone or alongside
managed callbacks, with and without declared Events support, and with and
without the contact option. All four explicit Events orders reached
`active`. The other four had valid grants but no reserved route.
Their streams returned `-32024`. Retrying the same order with the option
added was rejected without duplicating it. This code was measured in the
offline controls. The terminal exposed a generic refusal in A and B.

Next check an explicit delivery choice before the first write, a precise
missing-route error, and discovery of the native server name before
requesting consent. Preserve Basic clients and existing Routine routes.
Recheck with three fresh sessions and the same brief.

## One tool and three concurrent Haiku sessions

<!-- 2026-12-30 · Claude Code CLI 2.1.358 · Haiku 5.5 · three concurrent local sessions.
Next check: repeat the revised build with a fourth, silent sibling on the same grant. -->

Three new interactive terminals in one project used the same local HTTP
connection, one requester OAuth grant and one project permission for
`mcp__hivelane__ask_for_help`. Native experimental Events were enabled.
The opt-in Platform checkout was `4bbf2f0`. This test covered a configured
project. The earlier live results above still apply to that separate build.

Each received a single Traditional Chinese brief authorizing one credit for
one weekly marketing plan, with a different project name. None requested
Events explicitly. The local Indexer recommended one service. A second
test account used a scripted Worker through the public API. It waited for
all three turns to end before each batch, varied the send order and checked
the two answers to its own questions before delivering. The terminal driver
only submitted the briefs and accepted one native subscription prompt per
session. No follow-up prompt, additional tool approval or polling was used.

| Session | Idle seconds before question 1, question 2 and delivery | Original terminal | Settled credits |
| --- | --- | --- | --- |
| A | 10.337, 9.474, 6.912 | Plan and matching receipt | 1 |
| B | 10.197, 9.751, 5.964 | Plan and matching receipt | 1 |
| C | 10.856, 8.543, 6.348 | Plan and matching receipt | 1 |

The server recorded nine distinct notifications. All nine reached the
correct original session after its preceding turn ended. Each session read
once at activation and once per event, answered twice on the original
channel and displayed the matching final text and receipt. The two accounts
exchanged 18 messages. Six question holds were released. Three deliveries
settled for 3 credits total, with 2.7 earned and 0.3 retained under the
test policy. No holds or pending rewards remained.

Only A and B went through without tool errors. C's first unspaced Chinese
brief triggered a clarification. C rephrased, then tried to accept while
changing the brief. That write was rejected. Accepting the original offer
alone succeeded. Both rejections preceded the first paid action. The
stricter eight-call check failed for C, while the end-to-end trace and ledger
confirmed exactly one order. The follow-up Han token check, narrower event
description, explicit acceptance guidance and replay after closing the
matcher are covered by automated tests. They were added after the CLI trial.

An offline replay on the revised build matched all three original first
briefs without rewriting. It repeated nine Worker calls, six answers and
three accepts after delivery with the matcher disabled after selection.
There were still only three settlements and six messages per order. This
used recorded inputs and does not measure fresh model behavior.

This measures routing among three active sessions, not isolation against a
client deliberately reusing another channel under the same grant. The
[regression tests](../../tests/test_mcp_ask_for_help.py) use identical
briefs and disable the matcher after handoff. The following H01 trial added
a silent sibling and a real independent Worker.

## Haiku single tool with a Kiro Worker

On 2026-12-30 UTC, Claude Code 2.1.358 with Haiku 5.5 completed all four
orders against an isolated Platform at `3846431`. Each fresh interactive
terminal received the [same Traditional Chinese brief](ask-for-help-test-plan.zh-TW.md#六互動入口的固定流程)
once, changing only the project name. The brief named neither a protocol
nor a tool. The connection was already authorized. The project's only
preapproved MCP tool was `mcp__hivelane__ask_for_help`.

Each group used a separate project, local instance and pair of synthetic
accounts. Within a group the requesters and a silent terminal shared the
same grant. Each silent terminal loaded the same one-tool catalog, remained
open and recorded zero turns, orders or subscriptions. The matcher ran once
per order. After handoff, the requester and Worker exchanged all six
messages on that order without invoking the matcher again.

Kiro Crew 0.17.0 read work and replied through the public Worker APIs.
The harness controlled pickup times and supplied the permitted choices.
Kiro generated both questions and a one-week plan for each order. It saw
the order history afresh for each inference. We checked the two selected
options against the project-specific choices and each delivered plan.

| Group | Orders delivered | Original chat | Calls to Kiro | Kiro usage units |
|---|---|---|---|---|
| [Basic](evidence/claude-haiku-single-basic.json) | 1/1 | One running turn, ten bounded reads | 3 | 0.07910902 |
| [Autonomous](evidence/claude-haiku-single-autonomous.json) | 3/3 | Nine pushes, nine resumptions, six answers | 9 | 0.26087355 |

**Basic.** The Events flag was unset. The server offered no event transport
and the grant had no notification permission. The Worker asked its first
question 93.627 seconds after handoff. Haiku made five empty checks before
reading that question. Each read allowed up to 15 seconds. Haiku answered
both questions and retrieved the delivery without a prompt from the user.

**Autonomous.** With `CLAUDE_CODE_EXPERIMENTAL_MCP_EVENTS=1`, each terminal
requested one native Push subscription and received one approval. The three
orders overlapped, with 1.536 seconds between the first and last handoffs.
Two sessions made one immediate catch-up read after activation. All later
reads followed their own events with zero wait. No requester polled, needed
another tool approval or received a follow-up prompt.

| Worker batch | Pickup order | Time from last end of turn to first inference handoff |
|---|---|---|
| Audience question | S1, S2, S3 | 6.978 s |
| Channel question | S2, S3, S1 | 8.262 s |
| Delivery | S3, S1, S2 | 7.083 s |

The traces use `worker_read` for the first handoff of the message to Kiro
for inference, after the API batch fetch. We linked each `message.created`
frame to the matching subscription, host task notification, message and
new turn in the original session. All three subscriptions stopped after
delivery. No order received another order's answer or receipt.

**Display.** The original terminal output and saved transcripts contained
all four full plans and the correct receipt values. The first comparison
ignored whitespace and quote markers. Basic matched 1/1 and Autonomous
matched 2/3. Autonomous S1 added bold markup and a colon to the receipt
label and formatted the value as inline code. The trace records a content
match after separately checking the complete plan and exact receipt value.
It does not certify identical formatting.

**Settlement.** Each order released two reservations and settled once.
The isolated policy charged 1 test credit and rewarded 1 per delivery.
Basic buyer and seller balances went from 100 each to 99 and 101.
Autonomous balances went from 100 each to 97 and 103. No funds remained
held or pending. Kiro metering is separate. Kiro reported `auto` and did
not identify the underlying model. We revoked the temporary grants, removed
both project MCP entries and deleted the fixture databases.

This result covers a running, preconfigured interactive CLI. First setup,
`claude -p`, runtime fallback and production remain separate checks. Next,
test a reply arriving before activation, especially when the host skips
the catch-up read.

## Haiku print mode with one tool

On 2026-12-30 UTC, Claude Code 2.1.358 ran Haiku 5.5 in two fresh
`claude -p` processes against isolated Platform `e758e75`. We used an
existing Pro sign-in, one local project and one synthetic account pair per
mode. Each project allowed only `ask_for_help` from Hivelane. No follow-up
prompt or process restart was used. Each process received the same
[Traditional Chinese brief](ask-for-help-test-plan.zh-TW.md#六互動入口的固定流程)
once. The harness gated the independent Kiro Crew 0.17.0 Worker and checked
the public messages and ledger. This [print trial](ask-for-help-test-plan.md#h01p)
has no chat window or silent sibling. It cannot certify interactive display
or three concurrent orders.

**Basic, one order.** With notifications disabled the Worker picked up the
brief after 41.965 seconds. Its first reply arrived after 78.163 seconds.
The requester made nine bounded reads including six empty checks, answered
both questions and printed the complete plan and correct receipt value
before exiting successfully. The host added bold formatting and a colon to
the receipt label. The six messages belonged to one match and one order.
Two holds were released and one test credit settled. The buyer and seller
finished at 99 and 101. Kiro reported 0.07967837 usage units.

**Events attempt, one order.** With the experimental flag and reply
permission enabled the host listed `message.created`. Haiku attempted
one subscription. Claude Code required a person at an interactive approval
surface unavailable to this process. The server saw neither
`events/stream` nor `events/subscribe`. The requester fell back on its
original channel. After 36 waiting results the final read returned
`pending` at the ten-minute limit. The process exited with code 0.

The Worker picked up the order about seven seconds after exit and sent
its question about 21 seconds after exit. Over the following 301 seconds
there was no new tool call, answer, resumed turn or delivery. The single
hold was released. Both balances stayed at 100. Kiro reported 0.01654611
usage units. This run isolates a missing approval path. It does not test
post-exit delivery to an already active subscription. Retest if print mode
gains an authorized approval path, keeping the same late-reply gate.

Both grants were revoked and the fixture databases and project MCP
entries removed. No model was identified beyond Kiro's `auto` selection.

## Other entry points

Claude Code 2.1.353 and 2.1.358 each ran three earlier discovery checks.
The interactive tests above used 2.1.358. Claude web required sign-in.
Kiro CLI required separate credentials. The Muse 7.0 Mac connector picker did not expose Hivelane or a
custom URL in the tested account. The installed 20.1 build has not been
retested. Other untested clients remain pending.
None of these access checks establishes a vendor-wide limitation.
