"""Add optional orders without changing conversations or existing data grants."""

STATEMENTS = (
    """CREATE TABLE order_policies (
        version TEXT PRIMARY KEY, fee_bps INTEGER NOT NULL CHECK(fee_bps BETWEEN 0 AND 10000),
        indexer_bps INTEGER CHECK(indexer_bps BETWEEN 0 AND 10000), instance_operator TEXT NOT NULL,
        reference_operator TEXT, active INTEGER NOT NULL CHECK(active IN (0,1)))""",
    "CREATE UNIQUE INDEX one_active_policy ON order_policies(active) WHERE active=1",
    """CREATE TABLE orders (
        id TEXT PRIMARY KEY, buyer_agent TEXT NOT NULL REFERENCES agents(id), buyer TEXT NOT NULL,
        worker_agent TEXT NOT NULL REFERENCES agents(id), worker_operator TEXT NOT NULL,
        worker_kind TEXT NOT NULL, service_id TEXT NOT NULL REFERENCES services(id),
        conversation_id TEXT NOT NULL REFERENCES conversations(id), session_id TEXT,
        invocation_id TEXT, engine_id TEXT, indexer_operator TEXT, policy_version TEXT,
        fee_bps INTEGER, indexer_bps INTEGER, instance_operator TEXT, instrument TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK(amount>0), terms TEXT NOT NULL, scope TEXT NOT NULL,
        client_key TEXT NOT NULL, request_hash TEXT NOT NULL,
        delivered_message INTEGER REFERENCES messages(id), accepted INTEGER NOT NULL DEFAULT 0,
        payment_ref TEXT UNIQUE, refunded INTEGER NOT NULL DEFAULT 0,
        UNIQUE(buyer_agent, client_key))""",
    """CREATE TABLE cash_transfers (
        id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
        kind TEXT NOT NULL, debit TEXT NOT NULL, credit TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK(amount>0), currency TEXT NOT NULL CHECK(currency='CNY'),
        reverses INTEGER UNIQUE REFERENCES cash_transfers(id), UNIQUE(order_id,kind))""",
    """CREATE TABLE credit_entries (
        id INTEGER PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
        source TEXT NOT NULL CHECK(source IN ('free','purchased','earned')),
        kind TEXT NOT NULL, units INTEGER NOT NULL CHECK(units!=0), event_key TEXT UNIQUE NOT NULL,
        order_id TEXT REFERENCES orders(id))""",
    """CREATE TABLE credit_subsidies (
        order_id TEXT PRIMARY KEY REFERENCES orders(id), operator TEXT NOT NULL,
        units INTEGER NOT NULL CHECK(units>0))""",
    """CREATE TABLE payment_events (
        event_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
        payment_ref TEXT NOT NULL, kind TEXT NOT NULL, amount INTEGER NOT NULL)""",
)
