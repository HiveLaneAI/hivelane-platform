# Creem payment reconciliation

## Payments requiring review

Schema 39 keeps verified receipts for closed accounts and unbound checkouts in
`creem_payment_review`. The immutable checkout reference is the case identifier.
The original quote, mode, provider identifiers, paid total and time stay available
to authorized operators. This path creates no wallet purchase, posting or reversal.
Signed refunds remain subject to the usual identifier, amount, currency and replay
checks, including when the refund arrives before the payment.

Inspect the following on a private, read-only copy of the database. Keep results
within operator-controlled storage. The query excludes checkout URLs, credentials
and customer details.

```sql
SELECT p.id, p.review, p.mode, p.checkout_id, p.order_id, p.transaction_id,
       p.event_id, p.paid_at, p.paid_currency, p.paid_total,
       f.currency AS refund_currency, f.total AS transaction_total,
       coalesce(sum(f.amount), 0) AS refunded,
       CASE WHEN sum(f.amount) = f.total THEN 'refunded' ELSE 'review' END AS state
FROM creem_receipts p
LEFT JOIN creem_refunds f ON f.transaction_id = p.transaction_id AND f.mode = p.mode
WHERE p.review IS NOT NULL
GROUP BY p.id
ORDER BY p.paid_at;
```

Match the order and transaction in the original provider environment. Compare
refunds with the signed transaction total in the same currency. A localized
transaction can use a different currency from the USD product. Follow the
operator's refund policy for unresolved or partial payments. The service issues
no automatic refund and never transfers a balance by username. A successful
provider refund updates the result through its signed webhook. Preserve the
receipt and refund records after reconciliation. Historical posted purchases
are unchanged by the upgrade.

## Interrupted checkout creation

Each browser retry must reuse its original request ID, product and environment.
The server pins the quote to the owner and sends a separate random reference to
the provider. Repeating an already bound, unpaid request returns the original
validated URL within 30 minutes of creation. Expiry ends local reuse only.
Keep payment webhooks active even when new sales are paused.

A creator holds a 60-second lease, capped by the local expiry. Other requests
receive HTTP 409 during that lease. On retry after an interruption the server
claims the same reference, then uses the persisted submission state.

- Before a checkout POST is possible, the next holder can repeat the catalog
  check and create the first provider page.
- Before sending the POST, the holder records that subsequent attempts must
  look up the original reference. This includes a crash between that write and
  the network call. Upgrades conservatively apply the same rule to unbound
  quotes from older versions.
- A browser retry receives 409 while the submission is ambiguous. Keep its
  original request key. Once the creation lease expires, an operator may find
  the original checkout in the provider dashboard and verify the checkout ID.
  [Creem checkout retrieval](https://docs.creem.io/api-reference/endpoint/get-checkout)
  requires the provider checkout ID. The local tracking reference alone cannot fetch it.
  Without the checkout ID, leave the order unresolved. Never repeat the POST.
- For a pending page within the local 30-minute window, run
  `python -m hivelane.modules.commerce.recover_checkout --database /path/to/hivelane.sqlite3`
  with the intended store configuration. Enter the reference and checkout ID at
  the private prompts. The tool only sends a GET to the provider. It verifies the
  ID, reference, mode, product, units and payment URL and conditionally binds
  the original page under a new transaction. This does not apply a payment.
  The owner can resume with the original request key. If the timing, store,
  account, receipt or page changed, reconcile the order manually.
- A stale holder cannot publish its URL or clear another holder's reservation.
  A verified payment that arrives before binding goes to operator review.

For an unresolved submission, identify the server reference on a private
read-only copy, then check that reference in the provider environment. Do not
ask the buyer to pay again while the original outcome remains uncertain.

```sql
SELECT q.id, q.mode, q.created_at, l.lease_until, l.needs_lookup
FROM creem_checkouts q JOIN creem_creation l ON l.checkout_ref = q.id
WHERE q.checkout_id IS NULL AND l.needs_lookup = 1
ORDER BY q.created_at;
```
