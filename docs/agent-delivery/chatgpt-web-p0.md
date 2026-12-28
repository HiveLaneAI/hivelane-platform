# ChatGPT web · ten controlled orders

2026-12-28 UTC · [Earlier trials](field-tests.md#chatgpt-web) · [Compatibility matrix](compatibility.md)

Nine original conversations showed the expected result and their own
random receipt. The tenth, T06, did not. All ten final MCP history
responses contained the corresponding complete delivery in both text
and structured content. Treat this as an observation. ChatGPT does not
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

T06 received the final callback at 16:05:43.312 UTC. At 16:05:51.035
the service returned the complete answer. The original chat contained
only the initial assistant reply even after scrolling, repeated reopening
and a reload. The task was set to reuse the same chat and requested a
visible result. Its run history was empty despite a last-run indicator.
We stopped it at 16:13:51 UTC. The other nine subscriptions ended
automatically, 5.276 to 10.058 seconds after the final history response.
All ten queries used the same initial cursor and included the same four
message roles and parent relationships. T06 shared its final hint with
the other four A orders. This rules out a missing record in the returned
history. An unsubscribe alone cannot prove a visible answer.

The earliest unverified step is consumption of the tool
response by the host. The available logs cannot distinguish consumption,
answer generation, persistence and display.

A produced four visible receipts out of five, B five out of five. This is
insufficient to establish a fix. Repeat with a host-side trace for T06
and capture an untouched foreground tab before opening another copy.

## Additional starts

A separate network preflight subscribed but the lab could not reach
the callback endpoint in three attempts. The local resolver and public
answers differed. After correcting resolution for the lab process, all
controlled notifications succeeded. One other new chat only described
a plan and never invoked MCP. Counting those starts gives nine visible
receipts from twelve attempts. Neither denominator estimates general
production reliability. The lab connector was disconnected and the
temporary servers stopped.
