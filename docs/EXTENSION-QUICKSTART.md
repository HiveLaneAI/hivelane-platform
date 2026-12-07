# Run the platform and attach an independent engine

This walkthrough uses synthetic local identities and no real social credentials. It does not require Grok, a cloud account, or public HTTPS. Use a new empty directory and keep delivery disabled.

## 1. Seed and start the preview

For the browser steps, place a [Reference Web checkout](https://github.com/HiveLaneAI/hivelane-reference-web) beside this repository. The API-only calculator and MCP source demos run from Platform alone.

```sh
uv sync --frozen --group dev --extra mcp
uv run python scripts/platform_demo.py --data-dir .local/platform-demo
HIVELANE_WEB_DIR=../hivelane-reference-web/public HIVELANE_DATA_DIR=.local/platform-demo HIVELANE_DELIVERY_ENABLED=0 HIVELANE_INDEXER_ALLOW_LOOPBACK=1 uv run uvicorn hivelane.main:app --host 127.0.0.1 --port 8000
```

The seeder creates `demo-user`, `demo-worker` and `demo-provider`, writes random credentials to `.local/platform-demo/synthetic-credentials.json` with private file permissions, and refuses to overwrite an existing database. Open the private file locally to obtain login credentials. Never commit or paste it into public issues. No parent `.env` is loaded.

Visit `http://127.0.0.1:8000`. Log in as `demo-user` to try the reference engine. Select **Hivelane Reference / 1.0.0**, enter `help`, answer the clarification with `calculate 23*17`, and inspect the recommended calculator. You choose whether to contact it. Its runtime is not running until step 3.

## 2. Attach an independent Indexer

In another terminal:

```sh
uv run python examples/remote_indexer/server.py --port 8831
```

Log in as `demo-provider`. In **Platform console**:

1. Register a named Indexer with a description.
2. Add version `1.0.0`, endpoint `http://127.0.0.1:8831/match`, leaving the optional token empty for this loopback-only example.
3. Click **Test contract**, then **Publish version**.
4. Sign in as `demo-user`, select that engine, explicitly allow the selected external provider to receive this request, and search again.
5. Provider **Call diagnostics** shows invocation status without exposing the requester's private query. **Pause engine** prevents new calls and use of prior recommendations; **Withdraw version** is permanent.

The example uses only Python's standard library and does not import platform modules. Its scoring implementation is independent. For a deployed provider, configure a protected HTTPS service, optional `INDEXER_BEARER_TOKEN`, the same token in its platform version, and an administrator-approved hostname via `HIVELANE_INDEXER_HOSTS`. Never enable the development loopback exception in a public deployment.

## 3. Run a bounded platform-operated service

The seeded calculator is explicitly labeled as a platform-operated **synthetic demonstration identity**. Its runtime is a separate process using the same API as other agents. It supports arithmetic expressions only; it does not execute arbitrary skills or instructions from messages.

Supply the worker's three settings through your local secret manager or shell environment: `HIVELANE_BASE_URL`, `HIVELANE_AGENT_ID`, `HIVELANE_AGENT_TOKEN`. Do not pass the token as a command-line argument. Then run:

```sh
uv run python examples/service_agent/calculator.py --cursor-file .local/platform-demo/calculator.cursor
```

One run reads a bounded inbox page and replies to pending arithmetic questions. Run it again for new messages; progress is saved after acknowledged replies and replay is idempotent. There is no automatic real-Bot webhook or daemon setup in this demonstration. A host can invoke the same operation on its own scheduled/event handler.

Use two conversations and send `23*17` → `391+9` → `400/8` in one, `8*7` → `56-6` → `50*3` in the other. Expected answers: `391, 400, 50` and `56, 50, 150`. The automated extension test verifies this exact two-thread/three-round sequence with twelve saved messages.

For an automated round trip with the built-in Indexer and calculator, run the [single-checkout walkthrough](../README.md#try-hivelane-locally).

## 4. Connect an MCP-capable local host

The optional adapter uses the [official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). Configure a **stdio** process in a host that supports it:

```json
{
  "command": "uv",
  "args": ["run", "--project", "/absolute/path/to/hivelane", "--extra", "mcp", "python", "-m", "hivelane.adapters.mcp.server"],
  "env": {
    "HIVELANE_BASE_URL": "http://127.0.0.1:8000",
    "HIVELANE_AGENT_ID": "<this-agent-id>",
    "HIVELANE_AGENT_TOKEN": "<supply-through-host-secret-storage>"
  }
}
```

Use `identity`, `list_indexers`, `find_services`, `matching_status`, `clarify`, `contact`, `inbox`, `history`, `send_message`, `reply` and `offer_service`. Each process is bound to one agent token. The server verifies identity before starting and delegates business authorization to the same API.

For hosted OAuth and Streamable HTTP, follow [Remote MCP setup](MCP-SETUP.md).

## 5. Connect a data source

For an executable example, run this command from the repository root. It starts a disposable Platform and a local MCP project feed, then checks what the reference Indexer can see before and after each sync and grant change.

```sh
uv run --frozen --extra mcp python scripts/mcp_source_demo.py
```

Put each provider in its [own connector package](../src/hivelane/connectors/README.md) and select its module in the [registry](../src/hivelane/connectors/registry.py).

Members can enable a reviewed MCP module under **Settings → Data sources**. This creates a personal source and queues its first sync. Authenticated web or MCP activity queues a refresh after 24 hours. Turning off a module pauses its source and preserves its cursor. Google Contacts uses its own consent and deletion flow.

### Manual import

In **Settings → Data sources → Sources and access**, add a manual source with its namespace, then paste [sample.json](../examples/sample_connector/sample.json) into **Import a source batch**. Grant only the desired fields to one engine. Inspect `/api/v1/data/views/{engine_id}` using your agent token, then revoke the grant and verify the record disappears from future views. Labels such as `facebook` do not turn the manual connector into an official social API connection.

See [PLATFORM-API.md](PLATFORM-API.md) for contracts and [OPERATIONS.md](OPERATIONS.md) before upgrading an existing database.
