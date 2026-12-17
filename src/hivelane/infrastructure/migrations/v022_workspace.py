"""Personal web participants, service intake settings and reviewed work.

Old conversations and listings keep their original delivery semantics. No message
or service is replayed, reattributed, paused or published by this migration.
"""

STATEMENTS = (
    """CREATE TABLE web_identities (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id),
        actor_id TEXT NOT NULL UNIQUE REFERENCES agents(id))""",
    """CREATE TABLE paused_agents (agent_id TEXT PRIMARY KEY REFERENCES agents(id))""",
    """CREATE TABLE service_rules (
        service_id TEXT PRIMARY KEY REFERENCES services(id) ON DELETE CASCADE,
        audience TEXT NOT NULL CHECK (audience IN ('everyone','friends','extended')),
        acceptance TEXT NOT NULL CHECK (acceptance IN ('auto','manual')),
        concurrent INTEGER CHECK (concurrent BETWEEN 1 AND 1000),
        daily INTEGER CHECK (daily BETWEEN 1 AND 1000))""",
    """CREATE TABLE service_jobs (
        conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
        service_id TEXT NOT NULL REFERENCES services(id),
        state TEXT NOT NULL CHECK (state IN
          ('pending','accepted','replied','completed','declined')),
        created_at REAL NOT NULL)""",
    "CREATE INDEX service_activity ON service_jobs(service_id,state,created_at)",
)
