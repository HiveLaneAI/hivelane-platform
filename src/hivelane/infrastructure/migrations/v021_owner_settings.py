"""Keep authentication state and privacy policy separate from imported profile content."""

STATEMENTS = (
    """CREATE TABLE browser_sessions (
        token_hash TEXT PRIMARY KEY REFERENCES credentials(token_hash) ON DELETE CASCADE,
        id TEXT UNIQUE NOT NULL, label TEXT NOT NULL, created_at REAL NOT NULL)""",
    """CREATE TABLE account_preferences (
        account_id TEXT PRIMARY KEY REFERENCES accounts(id),
        password_set INTEGER NOT NULL DEFAULT 1 CHECK(password_set IN (0,1)),
        google_unlinked INTEGER NOT NULL DEFAULT 0 CHECK(google_unlinked IN (0,1)),
        tone TEXT NOT NULL DEFAULT 'sage',
        profile_audience TEXT NOT NULL DEFAULT 'friends',
        friends_audience TEXT NOT NULL DEFAULT 'private')""",
    # Historical Google/email sign-ups have an indistinguishable random password hash.
    # Require a recent provider sign-in until the next successful password login.
    """INSERT INTO account_preferences(account_id,password_set,friends_audience)
       SELECT a.id, (g.account_id IS NULL AND p.email IS NULL) OR a.must_change_password,
              CASE WHEN p.network_visible THEN 'friends' ELSE 'private' END
       FROM accounts a LEFT JOIN account_profiles p ON p.account_id=a.id
       LEFT JOIN google_identities g ON g.account_id=a.id""",
)
