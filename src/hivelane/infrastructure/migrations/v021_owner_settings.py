"""Keep authentication state and privacy policy separate from imported profile content."""

STATEMENTS = (
    """CREATE TABLE browser_sessions (
        token_hash TEXT PRIMARY KEY REFERENCES credentials(token_hash) ON DELETE CASCADE,
        id TEXT UNIQUE NOT NULL, label TEXT NOT NULL, created_at REAL NOT NULL)""",
    """CREATE TABLE account_preferences (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id),
        password_set INTEGER NOT NULL DEFAULT 1 CHECK(password_set IN (0,1)),
        legacy_google_login INTEGER NOT NULL DEFAULT 0 CHECK(legacy_google_login IN (0,1)),
        tone TEXT NOT NULL DEFAULT 'sage',
        profile_audience TEXT NOT NULL DEFAULT 'friends',
        friends_audience TEXT)""",
    # Historical Google/email sign-ups have an indistinguishable random password hash.
    # Require a recent provider sign-in until the next successful password login.
    # Only an existing unique Gmail import can be upgraded to a sign-in.
    # No contact import or email edit can create this one-time permission.
    """INSERT INTO account_preferences(account_id,password_set,legacy_google_login)
       SELECT a.id, (g.account_id IS NULL AND p.email IS NULL
                     AND (i.account_id IS NULL OR p.google_discovery_email IS NULL))
                    OR a.must_change_password,
              g.account_id IS NULL AND i.account_id IS NOT NULL AND
              coalesce(p.email,p.google_discovery_email,'') LIKE '%@gmail.com'
       FROM accounts a LEFT JOIN account_profiles p ON p.account_id=a.id
       LEFT JOIN google_identities g ON g.account_id=a.id
       LEFT JOIN profile_imports i ON i.account_id=a.id AND i.provider='google'""",
)
