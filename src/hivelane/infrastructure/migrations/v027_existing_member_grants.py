"""Apply the launch grant once per existing member, under the original 100-credit policy."""

# Schema 26 permanently seals policy 1 and gives each account at most one grant.
# Closed accounts retain their historical rows, as does the internal webhook tester.
STATEMENTS = (
    """INSERT INTO credit_grants(account_id,id,policy,created_at)
       SELECT id,lower(hex(randomblob(16))),1,unixepoch()
       FROM accounts
       WHERE username NOT GLOB '~closed_*'
         AND id != 'hivelane-connection-check'
         AND username != '!hivelane-connection-check'
       ON CONFLICT(account_id) DO NOTHING""",
)
