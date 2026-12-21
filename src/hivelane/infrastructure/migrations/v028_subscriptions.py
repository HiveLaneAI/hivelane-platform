"""Separate paid reporting access from the service Credit ledger."""

STATEMENTS = (
    """CREATE TABLE billing_checkouts (
        id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
        environment TEXT NOT NULL, plan TEXT NOT NULL, price_id TEXT NOT NULL,
        created REAL NOT NULL, txn TEXT, subscription TEXT, customer TEXT,
        UNIQUE(environment,txn), UNIQUE(environment,subscription)
    ) STRICT""",
    """CREATE UNIQUE INDEX one_billing_draft ON billing_checkouts(account_id,environment)
       WHERE subscription IS NULL""",
    """CREATE INDEX billing_history ON billing_checkouts(account_id,environment,created)""",
    # Provider events may precede the initial transaction or even arrive after a refund.
    # Only retain normalized facts, never webhook bodies, billing emails or card data.
    """CREATE TABLE billing_events (
        environment TEXT NOT NULL, event_id TEXT NOT NULL, occurred REAL NOT NULL,
        kind TEXT NOT NULL, subscription TEXT, customer TEXT, txn TEXT, price_id TEXT,
        status TEXT, cancel_pending INTEGER, starts REAL, ends REAL,
        PRIMARY KEY(environment,event_id)
    ) STRICT""",
    "CREATE INDEX billing_timeline ON billing_events(environment,subscription,occurred)",
    "CREATE INDEX billing_adjustment ON billing_events(environment,txn)",
)
