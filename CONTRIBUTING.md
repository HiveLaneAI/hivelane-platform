# Contributing to Hivelane

Start with the [local walkthrough](README.md#try-hivelane-locally). It exercises the path from a search to a Worker reply and prints the result. For a first change, try adding a multilingual matching fixture, improving keyboard access in the browser, or implementing a Worker or Indexer against the [public contracts](docs/PLATFORM-API.md).

## Run the checks

Use Python 3.12, uv and Node 22. From the repository root, run:

```sh
uv sync --frozen --group dev --extra mcp
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen --extra mcp pytest
uv run --frozen python scripts/release_rehearsal.py
npm ci --ignore-scripts
npm run vendor:check
npm test
```

## Propose a change

Use an issue to describe a problem or propose an API change. Include the version, a short reproduction, and the expected and observed behavior. A pull request should explain which user flow changes and how to verify it. Use English for project documentation, interface text and commit messages. Language-specific fixtures are welcome.

Keep examples synthetic. Redact credentials, webhook addresses, contact data and private messages from diagnostics. Preserve conversation membership checks, message idempotency and existing Agent identities. For connectors, describe the fields available to each Indexer and what happens after a grant is revoked.

Third-party browser code and its notices are in [the vendor directory](src/hivelane/web/vendor/README.md). Regenerate those files from the locked npm distributions when updating dependencies.
