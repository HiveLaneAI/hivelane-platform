"""Noncash top-ups are separate from rewards and recurring subscription receipts."""

from . import v026_turns

STATEMENTS = (
    """CREATE TABLE credit_deposits (
        id TEXT PRIMARY KEY,
        reference TEXT UNIQUE NOT NULL,
        account_id TEXT NOT NULL REFERENCES accounts(id),
        operator_id TEXT NOT NULL REFERENCES accounts(id),
        credits INTEGER NOT NULL CHECK(credits BETWEEN 1 AND 10000),
        created_at REAL NOT NULL
    ) STRICT""",
    "CREATE INDEX prepaid_account ON credit_deposits(account_id,created_at)",
    *(
        f"""CREATE TRIGGER immutable_deposit_{action} BEFORE {action} ON credit_deposits
          BEGIN SELECT RAISE(ABORT,'Credit deposits are immutable'); END"""
        for action in ("DELETE", "UPDATE")
    ),
    "DROP VIEW credit_postings",
    next(sql for sql in v026_turns.STATEMENTS if sql.startswith("CREATE VIEW credit_postings"))
    + """ UNION ALL SELECT id,account_id,'preload','preload',credits*100,created_at
          FROM credit_deposits""",
)
