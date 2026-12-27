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
