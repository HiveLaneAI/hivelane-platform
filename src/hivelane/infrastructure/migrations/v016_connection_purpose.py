STATEMENTS = (
    "ALTER TABLE oauth_grants ADD COLUMN setup_purpose TEXT "
    "CHECK (setup_purpose IN ('requester','worker','both'))",
)
