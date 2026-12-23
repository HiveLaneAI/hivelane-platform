"""Keep verified refunds even when they arrive before the original checkout."""

from . import v031_creem

STATEMENTS = (
    # Prior checkouts were test-only. Their tax-inclusive amounts were never persisted.
    """ALTER TABLE creem_checkouts ADD COLUMN mode TEXT NOT NULL DEFAULT 'test'
       CHECK (mode IN ('test','live'))""",
    """ALTER TABLE creem_checkouts ADD COLUMN paid_total INTEGER
       CHECK (paid_total IS NULL OR paid_total>=price_cents)""",
    """ALTER TABLE creem_checkouts ADD COLUMN paid_currency TEXT
       CHECK (paid_currency IS NULL OR paid_currency='USD')""",
    """CREATE TRIGGER seal_creem_mode BEFORE UPDATE ON creem_checkouts
       WHEN NEW.mode!=OLD.mode OR (NEW.paid_at IS NULL)!=(NEW.paid_total IS NULL)
         OR (NEW.paid_at IS NULL)!=(NEW.paid_currency IS NULL)
       BEGIN SELECT RAISE(ABORT,'Invalid checkout mode or settlement'); END""",
    """CREATE TABLE creem_refunds (
        refund_id TEXT PRIMARY KEY,
        event_id TEXT NOT NULL UNIQUE,
        mode TEXT NOT NULL CHECK (mode IN ('test','live')),
        order_id TEXT,
        transaction_id TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK (amount>0 AND amount<=total),
        total INTEGER NOT NULL,
        currency TEXT NOT NULL CHECK (currency GLOB '[A-Z][A-Z][A-Z]'),
        received_at REAL NOT NULL
    ) STRICT""",
    "CREATE INDEX refunds_transaction ON creem_refunds(transaction_id)",
    "CREATE INDEX refunds_order ON creem_refunds(order_id)",
    """CREATE TABLE creem_reversals (
        id TEXT PRIMARY KEY,
        refund_id TEXT NOT NULL UNIQUE REFERENCES creem_refunds(refund_id),
        checkout_ref TEXT NOT NULL REFERENCES creem_checkouts(id),
        hundredths INTEGER NOT NULL CHECK (hundredths>=0),
        posted_at REAL NOT NULL
    ) STRICT""",
    "CREATE INDEX reversals_checkout ON creem_reversals(checkout_ref)",
    *(
        f"""CREATE TRIGGER seal_{table}_{action} BEFORE {action} ON {table}
            BEGIN SELECT RAISE(ABORT,'Credit history cannot be changed'); END"""
        for table in ("creem_refunds", "creem_reversals")
        for action in ("DELETE", "UPDATE")
    ),
    "DROP VIEW credit_postings",
    next(sql for sql in v031_creem.STATEMENTS if sql.startswith("CREATE VIEW credit_postings"))
    + """ UNION ALL SELECT r.id,c.account_id,'creem','refund',-r.hundredths,r.posted_at
          FROM creem_reversals r JOIN creem_checkouts c ON c.id=r.checkout_ref""",
)
