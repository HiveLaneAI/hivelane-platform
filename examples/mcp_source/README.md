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

## Use or extend the module

The [project-feed package](../../src/hivelane/connectors/project_feed/__init__.py) reads the upstream tool and maps its project records. Its [synthetic MCP server](../../src/hivelane/connectors/project_feed/feed.py) supplies the two revisions used here. The [registry](../../src/hivelane/connectors/registry.py) enables this module under `project-feed`.

For a persistent source, create a connection with provider `project-feed` and a namespace. Set `HIVELANE_BASE_URL` and `HIVELANE_OWNER_TOKEN` in the owner's environment and run `uv run --frozen --extra mcp python -m hivelane.connectors sync CONNECTION_ID` once per page.

To contribute another provider, follow [Add a provider](../../src/hivelane/connectors/README.md#add-a-provider). For field grants, cursors and revocation, see the [source API](../../docs/PLATFORM-API.md#import-and-authorize-evidence).
