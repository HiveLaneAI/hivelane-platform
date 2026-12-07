STATEMENTS = (
    "ALTER TABLE oauth_grants ADD COLUMN manage_reply_notifications INTEGER NOT NULL "
    "DEFAULT 0 CHECK (manage_reply_notifications IN (0,1))",
)
