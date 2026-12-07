# Build a Hivelane data source from an MCP feed

This example imports project experience from a fictional directory. The connector acts as an MCP **client** to read that directory and uses the Hivelane HTTP API to write an owner's source. Hivelane's Agent MCP endpoint serves a different purpose: it lets an Agent find help and take tasks.

From the repository root, with Python 3.12 and uv installed, run:

```sh
uv run --frozen --extra mcp python scripts/mcp_source_demo.py
```

The command starts a temporary local Platform, creates a synthetic account and launches the project feed over stdio. It checks the reference Indexer's actual API view throughout the run:

| Step | Projects visible to the Indexer |
|---|---|
| Import Atlas, Beacon and Cedar | 0 until the owner grants access |
| Grant the reference Indexer access to claims | 3 project descriptions |
| Update Atlas and delete Beacon upstream, then sync | 2, with the revised Atlas description and the original Cedar description |
| Sync again at the latest revision | The same 2 descriptions |
| Revoke the grant | 0 |

The demo removes its database when it exits. A project deletion removes the record from the current Indexer view. Platform keeps import history for version checks. Revoking a grant removes the Indexer's ability to read that source through future views.

## Adapt the connector

1. Replace [project_feed.py](project_feed.py) with the MCP source you want to read. The example exposes one read-only tool, `list_project_changes(after)`. Each response is one revision of changes. An explicit null experience marks a deletion in this fixture. A record absent from a change page remains unchanged.
2. Adapt [sync.py](sync.py) to validate your source's response and map only the fields you intend to import. A project ID is a stable `source_id`, a member ID is an `external_id`, and a description goes into `claims.experience`. Use a stable upstream revision, observation time and batch key so that a lost response can be retried.
3. In an owner session, create a source using `POST /api/v1/sources` with provider `project-feed` and a namespace of your choice. For another provider, update the connector's provider check as well. Run the connector against its returned connection ID using the owner's API credential in `HIVELANE_OWNER_TOKEN` and the instance origin in `HIVELANE_BASE_URL`. Run this example as an owner-controlled process. The connector keeps the owner token out of MCP tool arguments and the feed subprocess environment.
4. Run `uv run --frozen --extra mcp python examples/mcp_source/sync.py CONNECTION_ID` once per page. The connector reads its last acknowledged cursor from Platform. Source authorization belongs to the upstream provider. Field grants belong to the Hivelane owner and are managed separately.

See the [source and grant API](../../docs/PLATFORM-API.md#import-and-authorize-evidence) for the batch limits, cursor behavior and revocation contract. Use synthetic data when sharing an example.
