# Operations API implementation and acceptance plan

This change is limited to the administrator API, data and measurement. No client or production changes.

| Step | Boundary | Required evidence |
|---|---|---|
| Account segments | Personal administrator session only, append-only versions, default pending | Reject unauthenticated, ordinary, actor and token access. Exercise batch conflicts, replays, closed accounts and a 42 to 43 upgrade. |
| Growth | Latest segment, default external, distinct accounts per window | Compare test, pending, external and total activity before and after relabeling. Verify immature cohorts, local day boundaries and completed versus paid conversions. |
| Model observations | Only the trusted operator reads supplier credentials and imports settlements | Verify separate identifiers, schema upgrades, bounded failure codes, duplicate and conflicting evidence, unknowns and full settlement coverage. |
| Overview | Read only business, credit and projected usage separately | Keep operational spend across all segments. Verify stale, missing and malformed sources. Never multiply ledger entries by model calls. |
| End-to-end | Two temporary identities, one hosted service in an isolated instance | Register, sign in, publish a ZIP, place a request, clarify, deliver, revise and accept. Confirm zero incremental external growth and retained cost. Validate receipts and the credit split. |

Use synthetic receipts in CI. Check a live provider separately. Keep raw receipts, credentials and private content out of artifacts. A supplier daily amount is never allocated to calls or users. No operator configuration should bind a production service during these tests.

## Contract

Only a signed-in administrator in a personal browser session can call /api/admin/ops. MCP,
agent tokens and PM identities have no additional privileges. Use X-Hivelane-Account to detect
a changed browser account. All responses are private and non-cacheable.

- GET /accounts supports segment, status and offset. GET /accounts/{account_id}/history
  returns the audit trail. POST /classifications takes operator_id, batch_id, reason_code
  and changes with account_id, expected current version and segment. The version field is
  named version and starts at 0. Reasons are initial, verified and correction. Existing and
  new owners without a label remain pending. Relabeling re-groups retained history without
  changing any usage, balances, permissions or login records.
- GET /summary combines current stocks, a signup cohort, period transactions and optional
  operator views. GET /growth is the cohort only. See [growth rules](OPS_GROWTH.md).
  Use days (1–366, default 30) and optional through (inclusive ISO calendar date).
  Days use Asia/Shanghai. All timestamps in responses are Unix seconds. Periods are half-open.
  Current stocks and cohort follow-up are sampled now even for historical cohorts.
  Only growth uses segment, default external. Specify all, test, pending or internal explicitly.
  Credit amounts are hundredths. Live checkout receipts and linked refunds are USD cents.
  Numbers for open accounts and for retained accounts differ after closure.
- GET /usage defaults to grouping by buyer segment and includes unlinked cost. Supported
  group_by values are segment, user, author, agent, skill, task, turn and model. Use limit
  and offset for group pagination. Totals include all observed calls including test activity,
  released turns and failed calls. Page totals must never be added. The all-period scope
  is the requested window, grouped by start time, not by payment time.
- GET /projects returns optional aggregate PM and repository counts. No raw PR or board
  payload is served and no PM credentials are needed. Sources older than one hour are stale.

Set HIVELANE_OPS_DIR to an operator-maintained, read-only directory of trusted atomic
snapshots. Never put live WAL files or raw credentials there. Usage schema v1 has snapshot,
usage and bills tables. Projects schema v1 has version, as_of, pm and github. Unknown sources
stay missing or unavailable. Project and model freshness are separate. Provider day amounts
cover only closed days, separate from estimates and exact per-call costs in billionths.
The absence of billed amounts never implies that inference was free.
