"""Credit amounts in hundredths. Existing v25 orders keep their own holds and terms."""

STATEMENTS = (
    "ALTER TABLE messages ADD COLUMN reply_kind TEXT CHECK(reply_kind IN ('question','delivery'))",
    "ALTER TABLE hosted_skills ADD COLUMN worker_id TEXT",
    "ALTER TABLE hosted_tasks ADD COLUMN worker_id TEXT",
    # The author must agree to the new price and runtime before taking new orders.
    "UPDATE hosted_skills SET status='paused' WHERE status='published'",
    """CREATE TABLE credit_policies (
        version INTEGER PRIMARY KEY,
        signup_credits INTEGER NOT NULL CHECK(signup_credits BETWEEN 0 AND 10000),
        skill_reward INTEGER NOT NULL CHECK(skill_reward BETWEEN 0 AND 100),
        agent_reward INTEGER NOT NULL CHECK(agent_reward BETWEEN 0 AND 100),
        updated_by TEXT NOT NULL, updated_at REAL NOT NULL) STRICT""",
    "INSERT INTO credit_policies VALUES (1,100,50,100,'system',unixepoch())",
    """CREATE TABLE credit_grants (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id),
        id TEXT UNIQUE NOT NULL,
        policy INTEGER NOT NULL REFERENCES credit_policies(version),
        created_at REAL NOT NULL) STRICT""",
    """CREATE TABLE credit_turns (
        turn_key TEXT PRIMARY KEY, id TEXT UNIQUE NOT NULL,
        channel TEXT NOT NULL CHECK(channel IN ('agent','skill')),
        reference TEXT NOT NULL, title TEXT NOT NULL,
        buyer TEXT NOT NULL REFERENCES accounts(id),
        seller TEXT NOT NULL REFERENCES accounts(id) CHECK(buyer<>seller),
        policy INTEGER NOT NULL REFERENCES credit_policies(version),
        reward INTEGER NOT NULL CHECK(reward BETWEEN 0 AND 100),
        state TEXT NOT NULL CHECK(state IN ('held','released','settled')),
        created_at REAL NOT NULL, updated_at REAL NOT NULL) STRICT""",
    "CREATE INDEX credit_thread ON credit_turns(channel,reference,state)",
    "CREATE UNIQUE INDEX one_skill_run ON credit_turns(reference) "
    "WHERE channel='skill' AND state='held'",
    "CREATE INDEX expiring_agent_turns ON credit_turns(created_at) "
    "WHERE channel='agent' AND state='held'",
    "CREATE INDEX credit_buyer ON credit_turns(buyer,state)",
    "CREATE INDEX credit_seller ON credit_turns(seller,state)",
    """CREATE TRIGGER seal_credit_quote BEFORE UPDATE ON credit_turns
        WHEN OLD.state!='held' OR NEW.state='held'
            OR OLD.turn_key!=NEW.turn_key OR OLD.id!=NEW.id OR OLD.channel!=NEW.channel
            OR OLD.reference!=NEW.reference OR OLD.title!=NEW.title
            OR OLD.buyer!=NEW.buyer OR OLD.seller!=NEW.seller OR OLD.policy!=NEW.policy
            OR OLD.reward!=NEW.reward OR OLD.created_at!=NEW.created_at
        BEGIN SELECT RAISE(ABORT,'Closed turn or changed quote'); END""",
    *(
        f"""CREATE TRIGGER seal_{table}_{action} BEFORE {action} ON {table}
            BEGIN SELECT RAISE(ABORT,'Credit history cannot be changed'); END"""
        for table in ("credit_policies", "credit_grants", "credit_turns")
        for action in ("DELETE", "UPDATE")
        if table != "credit_turns" or action == "DELETE"
    ),
    # One sealed row yields all three legs atomically. NULL is the platform, never a member.
    """CREATE VIEW credit_postings AS
        SELECT g.id, g.account_id, 'signup' AS channel, 'signup' AS kind,
               p.signup_credits*100 AS hundredths, g.created_at AS posted_at
        FROM credit_grants g JOIN credit_policies p ON g.policy=p.version
        UNION ALL SELECT id,buyer,channel,'spend',-100,updated_at
            FROM credit_turns WHERE state='settled'
        UNION ALL SELECT id,seller,channel,'income',reward,updated_at
            FROM credit_turns WHERE state='settled'
        UNION ALL SELECT id,NULL,channel,'platform',100-reward,updated_at
            FROM credit_turns WHERE state='settled'""",
)
