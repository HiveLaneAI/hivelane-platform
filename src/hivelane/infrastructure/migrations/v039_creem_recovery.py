"""Fence checkout creation and retain verified payments that cannot post to a wallet."""

STATEMENTS = (
    """CREATE TABLE creem_creation (
        checkout_ref TEXT PRIMARY KEY REFERENCES creem_checkouts(id),
        lease_token TEXT,
        lease_until REAL NOT NULL DEFAULT 0,
        needs_lookup INTEGER NOT NULL DEFAULT 0 CHECK(needs_lookup IN (0,1))
    ) STRICT""",
    # Earlier versions left no evidence of whether an unbound request had
    # reached the provider. Allow lookup only, never a second submission.
    """INSERT INTO creem_creation(checkout_ref,needs_lookup)
       SELECT id,1 FROM creem_checkouts WHERE checkout_id IS NULL""",
    """CREATE TABLE creem_payment_review (
        checkout_ref TEXT PRIMARY KEY REFERENCES creem_checkouts(id),
        reason TEXT NOT NULL CHECK(reason IN ('closed_account','unbound_checkout')),
        checkout_id TEXT NOT NULL UNIQUE,
        order_id TEXT NOT NULL UNIQUE,
        transaction_id TEXT NOT NULL UNIQUE,
        event_id TEXT NOT NULL UNIQUE,
        paid_total INTEGER NOT NULL CHECK(paid_total>0),
        paid_currency TEXT NOT NULL CHECK(paid_currency='USD'),
        paid_at REAL NOT NULL
    ) STRICT""",
    *(
        f"""CREATE TRIGGER seal_creem_review_{action} BEFORE {action} ON creem_payment_review
            BEGIN SELECT RAISE(ABORT,'Payment review history cannot be changed'); END"""
        for action in ("DELETE", "UPDATE")
    ),
    # Keep provider identifiers unique across both receipt paths. The existing
    # checkout and credit views continue to represent posted purchases only.
    *(
        f"""CREATE TRIGGER protect_reviewed_checkout_{action} BEFORE {action} ON creem_checkouts
            WHEN EXISTS (SELECT 1 FROM creem_payment_review
                WHERE checkout_ref=NEW.id OR checkout_id=NEW.checkout_id
                   OR order_id=NEW.order_id OR transaction_id=NEW.transaction_id
                   OR event_id=NEW.event_id)
            BEGIN SELECT RAISE(ABORT,'Conflicting payment review'); END"""
        for action in ("INSERT", "UPDATE")
    ),
    """CREATE TRIGGER check_creem_review BEFORE INSERT ON creem_payment_review
       WHEN EXISTS (SELECT 1 FROM creem_checkouts
           WHERE (id=NEW.checkout_ref AND (paid_at IS NOT NULL
                  OR (checkout_id IS NOT NULL AND checkout_id!=NEW.checkout_id)))
              OR (id!=NEW.checkout_ref AND checkout_id=NEW.checkout_id)
              OR order_id=NEW.order_id OR transaction_id=NEW.transaction_id
              OR event_id=NEW.event_id)
       BEGIN SELECT RAISE(ABORT,'Conflicting payment receipt'); END""",
    """CREATE VIEW creem_receipts AS
       SELECT id,account_id,mode,price_cents,credits,checkout_id,order_id,
          transaction_id,event_id,paid_total,paid_currency,paid_at,NULL AS review
       FROM creem_checkouts WHERE paid_at IS NOT NULL
       UNION ALL
       SELECT c.id,c.account_id,c.mode,c.price_cents,c.credits,r.checkout_id,r.order_id,
          r.transaction_id,r.event_id,r.paid_total,r.paid_currency,r.paid_at,r.reason AS review
       FROM creem_payment_review r JOIN creem_checkouts c ON c.id=r.checkout_ref""",
)
