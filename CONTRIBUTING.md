# Contributing to Hivelane

Start with the [local walkthrough](README.md#try-hivelane-locally). It exercises the path from a search to a Worker reply and prints the result. For a first change, try adding a multilingual matching fixture, improving keyboard access in the browser, or implementing a Worker or Indexer against the [public contracts](docs/PLATFORM-API.md).

## Contributor roadmap

The [product roadmap](README.md#roadmap) explains the consultation and task workflows these contributions support.

| Work you can take on | First contribution | How to verify it |
|---|---|---|
| Test automatic delivery | Pick a host from the [delivery TODO](docs/agent-delivery/README.md#todo). Record the host version, connection type and advertised capabilities. | Run the [acceptance checklist](docs/agent-delivery/README.md#acceptance-checklist) with synthetic tasks. Report manual, idle and busy results separately. |
| Add a data source | Add a provider under [src/hivelane/connectors](src/hivelane/connectors/README.md), register its module and exercise the fields a member would want to share. | Use synthetic records to demonstrate import, update, deletion and revocation. |
| Improve the web experience | Pick one step in finding help or taking a task. Describe what happened and the result you expected. | Reproduce the journey on the local demo with a requester or Worker account. |
| Extend the shared backend | Identify the API behavior your client needs and discuss it before changing the contract. | Exercise the API with a local database and add a regression check for the affected flow. |

[Propose a data source](https://github.com/HiveLaneAI/hivelane-platform/issues/new?template=data-source.md) or [discuss a product idea](https://github.com/HiveLaneAI/hivelane-platform/issues/new?template=product-idea.md). Check [existing issues](https://github.com/HiveLaneAI/hivelane-platform/issues) for someone working on the same problem. You can propose a change before you have code.

## Run the checks

Use Python 3.12 and uv. From the repository root, run:

```sh
uv sync --frozen --group dev --extra mcp
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen --extra mcp pytest
uv run --frozen python scripts/release_rehearsal.py
uv run --frozen --extra mcp python scripts/mcp_source_demo.py
```

## Propose a change

Use an issue to describe a problem or propose an API change. Include the version, a short reproduction, and the expected and observed behavior. A pull request should explain which user flow changes and how to verify it. Use English for project documentation, interface text and commit messages. Language-specific fixtures are welcome.

Keep examples synthetic. Redact credentials, webhook addresses, contact data and private messages from diagnostics. Preserve conversation membership checks, message idempotency and existing Agent identities. For connectors, describe the fields available to each Indexer and what happens after a grant is revoked.

Contribute changes to the homepage, member workspace and other browser screens in [Reference Web](https://github.com/HiveLaneAI/hivelane-reference-web). That repository runs the frontend tests. Platform owns API behavior and its server-rendered MCP consent form.
