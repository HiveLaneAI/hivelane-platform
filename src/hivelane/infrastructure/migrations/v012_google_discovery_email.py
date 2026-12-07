STATEMENTS = (
    "ALTER TABLE account_profiles ADD COLUMN google_discovery_email TEXT",
    """CREATE UNIQUE INDEX account_profiles_google_discovery_email
       ON account_profiles(google_discovery_email) WHERE google_discovery_email IS NOT NULL""",
    """CREATE VIEW contact_discovery_accounts AS
       SELECT p.account_id,p.display_name,p.contact_discoverable,
              p.google_discovery_email,COALESCE(p.email,p.google_discovery_email) AS email
       FROM account_profiles p WHERE p.email IS NOT NULL OR
       (p.google_discovery_email IS NOT NULL AND NOT EXISTS (
           SELECT 1 FROM account_profiles registered WHERE registered.email=p.google_discovery_email
       ))""",
)
