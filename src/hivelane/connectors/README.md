# Contribute an MCP data-source connector

Each provider has a Python package in this directory. [registry.py](registry.py) selects the modules the instance enables. Platform uses the registry to describe a source connection, and the owner-operated sync runner uses it to dispatch a read. Installing a module creates no source connections or Indexer grants.

## Add a provider

1. Create a package here, for example `portfolio/__init__.py`. Follow [project_feed](project_feed/__init__.py). Export a stable `connector_id` such as `"portfolio-v1"` and a function `sync(connection_id, cursor)`. The function reads one page from the upstream MCP tool and returns a [SyncBatch](../contracts/data_v1.py), or `None` when caught up. Put source-specific authorization, field mapping, updates and deletions in this package. Keep optional MCP dependencies inside the read path so the base API can start without them.
2. Import the package in [registry.py](registry.py) and add its provider name to `ENABLED_CONNECTORS`. For example:

   ```python
   from hivelane.connectors import portfolio, project_feed

   ENABLED_CONNECTORS = {
       "project-feed": project_feed,
       "portfolio": portfolio,
   }
   ```

3. Members can enable the module in **Settings → Data sources**. The platform queues a first sync, then refreshes on authenticated web or MCP activity when at least 24 hours have elapsed. A disabled module keeps its data and cursor. Set optional module attributes `display_name`, `description`, or `available` to describe runtime requirements in the settings page. For manual operation, create an owned source with `POST /api/v1/sources`, for example `{"provider":"portfolio","namespace":"my-portfolio"}`. Use its returned connection ID to run a sync. Configure `HIVELANE_BASE_URL` and `HIVELANE_OWNER_TOKEN` in the runner environment. The runner looks up the connection under this owner and supplies the module with its ID and last acknowledged cursor. Keep the owner's Platform token out of upstream tool arguments and subprocess environments.
4. Verify the upstream item ID stays stable across edits. Retries should produce the same batch key and observation time. Mark upstream deletions explicitly and check that unchanged records remain visible. Grant fields to one Indexer and verify that revoking the grant removes them from its next view.

```sh
uv run --frozen python -m hivelane.connectors list
uv run --frozen --extra mcp python -m hivelane.connectors sync CONNECTION_ID
```

Run the sync command once per page. The [project feed walkthrough](../../../examples/mcp_source/README.md) exercises this path with a temporary account and a synthetic upstream. GitHub contribution uploads and manual batch imports use their existing [HTTP contracts](../../../docs/PLATFORM-API.md#import-and-authorize-evidence).

[Google Contacts](google_contacts/__init__.py) uses separate, per-member Google consent and a private matching cache. Turning it off deletes that cache and its refresh credential. Its contact data stays outside the evidence and Indexer APIs.

## Select sources for a deployment

Set `HIVELANE_SOURCE_CONNECTORS` to a comma-separated subset of registered names
on the server and on its sync runner. An explicit empty value disables all named
MCP sources. Omitting the variable keeps the registry defaults. Unknown names
fail startup. Disabling a source in the deployment pauses queued work and keeps
existing owner choices and grants. Google Contacts uses its separate Google
configuration and consent flow.
