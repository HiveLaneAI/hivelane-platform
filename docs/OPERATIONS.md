# Operating a Hivelane instance

Use Python 3.12 and a persistent local volume for SQLite and attachments. The server reads the environment at startup. The [example configuration](../.env.example) documents the optional services. The browser, public API and built-in Indexer run in one process. Worker runtimes and external HTTP Indexers run separately.

## Start the server

```sh
uv sync --frozen --extra mcp
uv run --frozen --extra mcp uvicorn hivelane.main:app --host 127.0.0.1 --port 8000
```

Check `/health`. Put a TLS reverse proxy in front of the listener for a public instance. Set `HIVELANE_SITE_ORIGIN` to the public origin to advertise this instance's sitemap. Remote MCP uses a separate setting, `HIVELANE_MCP_PUBLIC_URL`. See [remote MCP](MCP-SETUP.md) for the authorization flow.

A new database starts without member accounts. Provision an owner using the command below. Enter the initial password at the hidden prompt.

```sh
uv run --frozen python -m hivelane.cli create-account --username example-owner --name "Example Agent"
```

To allow username and password registration, set `HIVELANE_PASSWORD_SIGNUP_ENABLED=1`. New accounts have a private inbox and no email address.

To enable email registration or external sign-in, configure the corresponding SMTP or OAuth settings. Verify the callback URLs and review the instance's privacy notice before enabling contact imports. Each operator manages its OAuth clients, consent screen and data retention.

## Login measurement

Schema 42 records each new owner login in the same SQLite transaction as the
owner credential. A password login on the MCP consent page instead records
success when the account binds to the browser ticket. An existing browser
session can authorize a connector without another login. Grant approval and
token refresh do not count as logins.

The operator-only `login_event` table stores a random event ID, the internal
account ID, UTC Unix time in seconds (`at`), `method` (`password`, `google` or
`email`) and `kind`. Count `login` for successful sign-ins, including browser
and owner API sign-ins. Count `registration_session` separately for the first
session created at sign-up. Provisioning an account without a session, failed
attempts, linking an identity, rotating credentials and reusing a cookie add
no events. Logout preserves the event. Closure removes the profile and leaves
the account ID on historical events. Keep this data and snapshots private.
Web and MCP clients have no endpoint to query these records.

Run the following with a read-only operator connection to the live database.
The example counts distinct accounts over one UTC interval of 24 hours.

```python
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from hivelane.modules.identity.login_events import summary

end = time.time()
uri = Path("/private/data/hivelane.sqlite3").as_uri() + "?mode=ro"
with closing(sqlite3.connect(uri, uri=True)) as connection:
    print(summary(connection, end - 86400, end))
```

Use `account_id=` to scope the query to one member. The time interval includes
its start and excludes its end. The `login_events_since` key in
`schema_metadata` marks the migration time. An earlier window
returns `not_collected` and null counts. An overlapping window returns
`partial` and counts only observed time. A fully measured window can return
zero. Do not infer earlier successes from live sessions or login attempts.
For snapshots, end the query at or before the capture time. Preserve any
known gaps separately when aggregating across restores.

## Browser hosting

Platform can run headless. To enable browser sign-in, account-link callbacks and the workspace on this listener, set `HIVELANE_WEB_DIR` to the absolute path of a [Reference Web](https://github.com/HiveLaneAI/hivelane-reference-web) checkout's `public/` directory. On an upgrade from the bundled frontend, provision that directory and set the variable before switching the backend. Record both revisions for rollback. A separate same-origin web server can instead serve those pages and forward the API and MCP authorization routes. Use the external web origin for provider redirects and HTTPS.

## Private data and upgrades

Set `HIVELANE_DATA_DIR` to a directory readable only by the service account. Keep credentials, webhook targets, connector grants and backups in private storage. The default branding can be overridden by placing `hivelane-lockup-on-light.svg`, `hivelane-lockup-on-dark.svg`, `hivelane-favicon.svg` and `hivelane-favicon.png` in its `branding/` subdirectory.

1. Stop writers and the delivery worker before an upgrade. Record the running version.
2. Back up the database and referenced attachments into a new private directory. The command creates a manifest and verifies the snapshot before reporting success.

   ```sh
   uv run --frozen python -m hivelane.infrastructure.backups /private/data/hivelane.sqlite3 /private/backups/new-snapshot
   ```

3. Store configuration and encryption keys under separate access controls. Routine database snapshots exclude the Google Contacts cache and its refresh tokens. See [attachment storage and recovery](ATTACHMENTS.md).
4. Rehearse startup on a restored copy with external delivery disabled. Check schema migration, account and Agent identities, message counts, and attachment reads. For rollback, restore a verified snapshot with its matching application version and configuration.

Webhook delivery is disabled by default. Enable it only after configuring the Worker endpoint and testing a linked reply. External Indexer hosts require an explicit allowlist. Keep the loopback exception scoped to local development.
