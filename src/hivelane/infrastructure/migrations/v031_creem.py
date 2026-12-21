"""Bind each local test checkout to an immutable quote and at most one paid receipt."""

from . import v030_credit_deposits

STATEMENTS = (
    """CREATE TABLE creem_checkouts (
        id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL REFERENCES accounts(id),
        request_key TEXT NOT NULL,
        pack TEXT NOT NULL,
        product TEXT NOT NULL,
        price_cents INTEGER NOT NULL CHECK(price_cents>0),
        credits INTEGER NOT NULL CHECK(credits>0),
        created_at REAL NOT NULL,
        checkout_id TEXT UNIQUE,
        checkout_url TEXT,
        order_id TEXT UNIQUE,
        transaction_id TEXT UNIQUE,
        event_id TEXT UNIQUE,
        paid_at REAL,
        UNIQUE(account_id,request_key),
        CHECK ((checkout_id IS NULL) = (checkout_url IS NULL)),
        CHECK ((paid_at IS NULL) = (order_id IS NULL)),
        CHECK ((paid_at IS NULL) = (transaction_id IS NULL)),
        CHECK ((paid_at IS NULL) = (event_id IS NULL)),
        CHECK (paid_at IS NULL OR checkout_id IS NOT NULL)
    ) STRICT""",
    """CREATE TRIGGER seal_creem_order BEFORE UPDATE ON creem_checkouts
        WHEN OLD.paid_at IS NOT NULL OR NEW.id!=OLD.id OR NEW.account_id!=OLD.account_id
            OR NEW.request_key!=OLD.request_key OR NEW.pack!=OLD.pack
            OR NEW.product!=OLD.product OR NEW.price_cents!=OLD.price_cents
            OR NEW.credits!=OLD.credits OR NEW.created_at!=OLD.created_at
            OR (OLD.checkout_id IS NOT NULL AND (NEW.checkout_id IS NOT OLD.checkout_id
                OR NEW.checkout_url IS NOT OLD.checkout_url))
        BEGIN SELECT RAISE(ABORT,'Sealed checkout'); END""",
    """CREATE TRIGGER retain_creem_order BEFORE DELETE ON creem_checkouts
        WHEN OLD.checkout_id IS NOT NULL
        BEGIN SELECT RAISE(ABORT,'Sealed checkout'); END""",
    "DROP VIEW credit_postings",
    next(
        sql
        for sql in v030_credit_deposits.STATEMENTS
        if sql.startswith("CREATE VIEW credit_postings")
    )
    + """ UNION ALL SELECT id,account_id,'creem','preload',credits*100,paid_at
          FROM creem_checkouts WHERE paid_at IS NOT NULL""",
)
