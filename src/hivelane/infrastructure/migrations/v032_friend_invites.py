"""Keep invitation provenance separate from the existing two-party relationship."""

STATEMENTS = (
    """CREATE TABLE friend_invites (
        id TEXT PRIMARY KEY,
        owner TEXT NOT NULL REFERENCES accounts(id),
        request_id TEXT NOT NULL, replaces TEXT,
        code_hash TEXT UNIQUE NOT NULL, sealed BLOB,
        created_at REAL NOT NULL, expires_at REAL NOT NULL, revoked_at REAL,
        remaining INTEGER NOT NULL DEFAULT 20 CHECK(remaining BETWEEN 0 AND 20),
        UNIQUE(owner,request_id)
    ) STRICT""",
    """CREATE UNIQUE INDEX friend_invites_current ON friend_invites(owner)
       WHERE revoked_at IS NULL""",
    "CREATE INDEX friend_invites_expiry ON friend_invites(expires_at)",
    """CREATE TABLE friend_invite_visits (
        invite TEXT NOT NULL REFERENCES friend_invites(id) ON DELETE CASCADE,
        viewer TEXT NOT NULL REFERENCES accounts(id),
        previewed_at REAL NOT NULL, contact_id TEXT UNIQUE,
        requested_at REAL, accepted_at REAL, closed_at REAL,
        outcome TEXT CHECK(outcome IN ('declined','withdrawn','removed')),
        PRIMARY KEY(invite,viewer)
    ) STRICT""",
    "CREATE INDEX friend_invite_viewer ON friend_invite_visits(viewer)",
    """CREATE TABLE friend_invite_shares (
        invite TEXT NOT NULL REFERENCES friend_invites(id) ON DELETE CASCADE,
        method TEXT NOT NULL CHECK(method IN ('link','code','agent','native')),
        attempts INTEGER NOT NULL, PRIMARY KEY(invite,method)
    ) STRICT""",
)
