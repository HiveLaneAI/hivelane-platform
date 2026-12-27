# Growth metrics for Platform administrators

Read the growth report in the same database snapshot as the administrative totals.
The default segment is `external`. The administrator can also select `internal`,
`test`, `pending` or `all`. A missing classification is pending. The latest
revision applies to the entire retained history, including registrations by
owners whose accounts have closed. System actors and connection checks are
excluded. Segment selection changes the reporting population only. Metering
and supplier costs still include work performed for test accounts.

## Window and coverage

The API uses Unix seconds. Start is inclusive and end is exclusive. The
current read time is `as_of`. Shanghai calendar days determine retention.
The report counts registrations, distinct active owners, orders and distinct
buyers **during the selected window**. A returning owner can be active
without joining that window's registration cohort.

Each matching session, request board post and buyer input to a hosted or
Agent service counts as business activity. Multiple activities by one owner
count once. Provider replies, ordinary direct messages, login events, system
messages and delivery retries are excluded. Each hosted task or Agent service
job counts once as an order, regardless of revisions.

Successful logins and registration sessions are separate. The top-level
`logins`, `login_users` and `registration_sessions` require complete window
coverage from the login ledger. Earlier or partially covered windows return
null for these fields. `observed_auth` gives the actual covered subinterval
and its counts. A measured zero means the source covers the interval and
no matching events occurred.

## Registration conversions

Each conversion counts distinct members of the registration cohort who met
the condition between registration and the current sample. The rate divides
by the full cohort size. A zero-size cohort gives a null rate. The conditions
are independent. For example, a buyer can order directly from a service link
without ever matching.

| Field | Evidence |
| --- | --- |
| matched | Started a matching session |
| active | Initiated business activity |
| ordered | Created a hosted task or Agent service job |
| delivered | Received a settled service turn linked to the job and both participants |
| completed | The job is complete in this snapshot |
| paid | At least one live Creem payment posted to the wallet |
| net_paid | At least one such purchase retains credits after posted refund reversals |

Credit grants, manual deposits, test checkout receipts, payments awaiting
review, reservations and consumption of free credits cannot create a paid
conversion. Historical live purchases remain in `paid` after a full refund.
`net_paid` describes purchase reversals independently of spending.

Outcomes can mature after the registration window closes. Agent jobs record
current completion state without a completion timestamp, so a report for
an old cohort describes outcomes observed now. Counts use retained evidence
only. Legacy deliveries without a linked settlement cannot establish a
`delivered` conversion.

## Return on a specific day

For D1, D7 and D30, `eligible` counts cohort members whose target day has
fully elapsed. `retained` counts eligible members with business activity
on that exact day. The rate equals retained divided by eligible. Later days
do not substitute for a missed day. `immature` counts registrations still
waiting for the end of the target day. With no eligible members, both
retained and rate are null.

A member who registers on January 10 at 23:59 Shanghai time and posts on
January 11 at 00:01 counts as retained on D1 once January 12 begins.
