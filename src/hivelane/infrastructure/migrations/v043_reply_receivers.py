"""Remember which connection registered an Agent's reply webhook."""

STATEMENTS = (
    # As in worker_receivers, the grant ID outlives the grant. A webhook saved by the owner
    # has a NULL grant. One saved before this migration has no row and keeps working.
    """CREATE TABLE reply_receivers(
       agent_id TEXT PRIMARY KEY REFERENCES agents(id) ON DELETE CASCADE,
       revision TEXT, grant_id TEXT
    ) STRICT""",
)
