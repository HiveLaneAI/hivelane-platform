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
