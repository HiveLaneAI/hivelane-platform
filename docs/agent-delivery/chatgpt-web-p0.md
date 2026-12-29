# ChatGPT web · ten controlled orders

2026-12-28 UTC · [Earlier trials](field-tests.md#chatgpt-web) · [Compatibility matrix](compatibility.md)

Nine original conversations showed the expected result and their own
random receipt. T06 did not. All ten final MCP history responses contained
the corresponding complete delivery in both text and structured content
at the Platform boundary. Treat this as an observation. ChatGPT does not
expose the turn and trigger records needed for a full requester trace.

## Design

Each new web chat received a single brief through the same temporary
connector. We staggered the chats on one signed-in web account. Several
were active at once. Each order had separate synthetic requester and
Worker accounts, a disposable grant and an isolated Platform database.
The Worker read the initial quantity of 37 cartons, waited 60 seconds,
asked about the contents, then read the authorized answer of 24 cans
per carton on that same order. After another 30 seconds it sent 888
cans and a fresh receipt linked to the supplement. No person followed up.

ChatGPT registered the callback itself. There was one immediate catch-up
and one zero-wait history query after each of two accepted notifications
per order. No recurring requester checks or externally injected prompts
were used. We matched parent IDs, Worker reads, the delivery, both
representations of the final tool output and the receipt in the web chat.
No independent continuously idle control or internal ChatGPT trace was
available.

We varied the runtime hints returned with contact, history and follow-up
on build `fffc98e`. A used a short instruction to avoid polling and check
chat routing. B explicitly requested visible delivery with the receipt.
Both kept the same event description with visible-answer guidance.
The order was fixed. This comparison did not test the later Platform
patches or isolate the effects of timing, account load or model variation.

## Observations

The two latency columns measure seconds from callback HTTP 200 to the
corresponding server history response. They do not measure time to a
visible answer. Each of the 20 callbacks succeeded on the first attempt.

| Order | Hint | Question (s) | Delivery (s) | Original tab at bottom | Reopened original |
|---|---|---:|---:|---|---|
| T01 | A | 21.636 | 82.306 | Match | Match |
| T02 | B | 72.904 | 85.858 | Match | Match |
| T03 | B | 47.068 | 15.279 | Match | Match |
| T04 | A | 14.298 | 77.391 | Match | Match |
| T05 | B | 64.234 | 15.460 | Match | Match |
| T06 | A | 52.011 | 7.723 | Absent | Absent |
| T07 | A | 40.958 | 14.890 | Match | Match |
| T08 | B | 14.652 | 32.063 | Match | Match |
| T09 | A | 153.751 | 15.272 | Match | Match |
| T10 | B | 80.742 | 36.473 | Match | Match |

The initial open-tab inspections missed the deliveries. For nine orders
the original tab showed the correct receipt after scrolling to the bottom
without a reload. Separately opened copies of the same chats also showed
the receipts. The copies were opened before the scroll check, so the
effect of scrolling alone is unknown. Count visible results in the
original conversation independently of the task list.

The T06 callback returned HTTP 200 at 16:05:43.312 UTC. At 16:05:51.035
Platform logged the complete answer to a history call. The original chat contained
only the initial assistant reply even after scrolling, repeated reopening
and a reload. The task was set to reuse the same chat and requested a
visible result. Its run history was empty despite a last-run indicator.
We stopped it at 16:13:51 UTC. The other nine subscriptions ended
automatically, 5.276 to 10.058 seconds after the final history response.
All ten queries used the same initial cursor and included the same four
message roles and parent relationships. T06 shared its final hint with
the other four A orders. This rules out a missing record in the returned
history. An unsubscribe alone cannot prove a visible answer.

### T06 boundary audit

A December 29 replay of the ten server and relay logs found a gap in the
original instrumentation. The inner relay counted 4,289 bytes in 54 ms for
T06. It logged completion **before** sending the final ASGI body frame. The
outer relay had no end-of-response record. The first unknown is whether
the response finished leaving the relay. The callback acknowledgment came
from a different HTTP request. It cannot establish receipt of the tool result.

| Explanation | Check | What we learned |
|---|---|---|
| Wrong order, missing result or failed callback | Compare both Worker reads, parents, order, receipt, both output forms and attempts | All ten matched up to the instrumented boundary. All 20 callbacks returned 200 on their first attempt. |
| Slow or unusually large tool response | Compare T06 with the nine matches | The successful inner responses ranged from 4,285 to 4,765 bytes and 24 to 67 ms. T06 fell inside both ranges. |
| Concurrent chats | Count other open orders at the final read | Two for T06, zero to four for the matches. No overlapping relay call was observed at that read. This cannot exclude background scheduling contention. |
| Timing or guidance | Compare the final callback-to-history latency, wording and cleanup | T06 was fastest at 7.723 s, compared with 14.890–85.858 s. Four other chats succeeded with the short hint. Only T06 required a manual stop, 480.359 s later. None of these associations isolates a cause. |
| Screen update only | Scroll, reopen and reload T06 | No receipt was visible even after reopening. Evidence is missing for the outer send, host consumption, generation and persistence. |

A produced four visible receipts out of five, B five out of five. This is
insufficient to establish a fix. Do not retry a paid order because a
receipt is missing. Recover on the same order with a history read.

## Additional starts

A separate network preflight subscribed but the lab could not reach
the callback endpoint in three attempts. The local resolver and public
answers differed. After correcting resolution for the lab process, all
controlled notifications succeeded. One other new chat only described
a plan and never invoked MCP. Counting those starts gives nine visible
receipts from twelve attempts. Neither denominator estimates general
production reliability. The lab connector was disconnected and the
temporary servers stopped.

## December 29 recheck

We reopened T06 at 12:43 UTC the next day. The original chat still showed
one user brief and only the first assistant answer. The brief explicitly
requested the delivery and receipt in that chat. The response said it was
waiting for a reply. There was no supplement, total or receipt. A stale
viewport alone does not explain this observation.

For fresh orders we used ChatGPT web 6.2 Sol High and a scripted Worker
on disposable Platform accounts. The Worker waited 60 seconds before its
question and another 30 after reading the answer. We compared the lengths
and digests of responses at the inner and outer relays after their final
ASGI frames. Each successful comparison covers the application boundary
only. We inspected the live original before scrolling, then checked the
same conversation for persistence. The original ten-order denominator
remains unchanged.

### Current guidance

On `bba0cbb` the initial answer was complete by 12:38:33 UTC. The Worker
asked at 12:38:53. The host made one activation read and one immediate
read after each callback. The callback-to-history intervals were 21.483
and 22.873 seconds. The Worker read the authorized answer. Both relays
recorded the same 5,345-byte final response at 12:40:19.065, followed by
unsubscribe 8.408 seconds later.

At 12:41:18.637 the original page still lacked the receipt. The answer
to the question was below the viewport. After clicking **Scroll to bottom**
we saw the exact delivery and receipt at 12:41:23.209. Reloading the same
URL preserved them. There was one user message. A concurrent UI update in
that interval remains possible. These checks establish a saved result,
but do not prove the chat automatically brought it into view.

### Test isolation

One attempted replay of T06 failed because of the lab. The relay selected
a new synthetic account for an unscoped identity call after contact. The
host noticed the discrepancy when the question arrived, refused to answer
and reported the problem in the original chat. We paused that subscription
and confirmed unsubscribe. Count this as a separate invalid replay.
All ten historical orders had a single identity check before contact.
None showed the second identity check observed here. For subsequent
trials the relay served one fixed grant for the entire run, including
identity checks outside the order. No production account was connected.

### Isolated replay of the short hint

We checked out the original `fffc98e` sources in a separate directory and
matched T06's brief verbatim. The short runtime hint matched the historical
digest. The order ran alone through a fixed grant. This changes concurrency
and timing, so it cannot establish which change affects reliability.

The initial answer had finished by 12:50:26 UTC. The Worker asked at
12:50:51. The first callback attempt ended with a network error after
10.010 seconds, without an HTTP status. Platform's retry received 200 at
12:51:34. The host read the question once and sent one supplement. The
Worker read it, and by 12:52:12 we could see the response in the original
chat transcript below the viewport. Delivery followed at 12:52:30. The
final callback received 200 on its first attempt. The final history read
followed 26.517 seconds later. Both relay digests matched for the 4,271
bytes and the host unsubscribed after 9.153 seconds. T06 had no callback
retry. This new network error cannot account for the old missing answer.

At 12:53:59 the untouched page still ended at the supplement. After
**Scroll to bottom** the original tab displayed the matching delivery by
12:54:09. The same result survived a reload. One user brief was present.
This replay did not reproduce T06's persistent absence. Both versions
showed a difference between what an untouched tab presented and what was
available after scrolling. Neither exposes an internal wake identifier.
Keep Autonomous at **Observed**. The next diagnostic for T06 is a
host-side trace covering both event runs, consumption of the final tool
result and the decision to append or suppress each answer.

### Basic checks

One fresh Basic chat on `bba0cbb` used five 15-second checks. The first
two returned empty, the third returned the question, the fourth returned
empty and the fifth returned the delivery. We matched the original answer
and receipt. An earlier chat on the same plugin stayed unchanged, but its
underlying test grant differed. This is an observation only.

A [controlled Basic repeat](evidence/chatgpt-web-basic.json) passed with
one fixed grant on `bba0cbb`. Both fresh chats used ChatGPT web 6.2 Sol
High, MCP 2026-07-28 and the same plugin. The control checked identity
once and ended with OK before the test began. We matched the same Agent
identity in the requester's first call. The control's URL, transcript
and turn count stayed unchanged through the test and recheck.

| Read | Cursor | Wait requested | Relay duration | Result |
|---|---:|---:|---:|---|
| 1 | 1 | 15 s | 15.055 s | Empty |
| 2 | 1 | 15 s | 15.043 s | Empty |
| 3 | 1 | 15 s | 15.049 s | Empty |
| 4 | 1 | 15 s | 0.025 s | The linked question was ready |
| 5 | 3 | 15 s | 15.052 s | Empty |
| 6 | 3 | 15 s | 15.038 s | Linked delivery and matching receipt |

The Worker received only the carton count in the first message and the
pack size in the supplement. No event subscription or callback occurred.
The original chat had one user message and visibly showed the exact
888-can delivery and receipt, which survived a reload. The result time
in the trace records our first completed-answer check, not a server
timestamp for rendering. This verifies Basic while the chat is active.
We disconnected the temporary plugin and removed the relay and test data.
