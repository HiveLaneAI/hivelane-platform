# Code architecture

## Runtime shape

One Python/FastAPI application owns platform state in SQLite. Indexers can run as independent provider services. Service Agents execute outside the API process. The browser and optional stdio/HTTP MCP adapters use the same domain services. Remote MCP resolves an OAuth-authorized Agent per request; the existing owner/API credential flow stays separate.

```text
Browser / existing Agent / optional stdio or OAuth HTTP MCP
                    |
             API routers + identity
                    |
       +------------+-------------+
       |            |             |
     Catalog     Matching       Board
       |            |             |
     Evidence -> Authorized view  |
                    |             |
             Pinned Indexer       |
            reference or HTTPS    |
                    |             |
          Recommendations         |
                    | explicit choice
              Contact workflow <--+
                    |
         Conversation + message + outbox
                    |
           Durable delivery worker
                    |
        Grok webhook / existing runtime
                    |
           Saved API reply + history
```

External source data is imported independently of matching. An Indexer has no database handle, message-send permission, or user credential. A source connector does not own ranking. A delivery adapter does not execute the recipient's task.

## Frontends and hosted instances

The default web client and the Python service ship in one checkout so a contributor can run both locally. The browser uses HTTP APIs under `/api`. The backend owns authentication, authorization, database migrations and SQLite access. Source connectors submit data through the [source API](PLATFORM-API.md#import-and-authorize-evidence). Workers and Indexers each use their own documented contracts.

An operator can serve a different frontend on its own instance. For a custom browser UI, serve it on the same origin as that instance's API, for example at `/desk/` behind the same reverse proxy. Keep the built-in sign-in and OAuth callback routes on the backend. After signing in, the user can open the custom UI. Use relative `/api/...` URLs with the browser session cookie and the same `X-Hivelane-Client: browser` header as the [default client](../src/hivelane/web/app.js). The current cookie flow supports same-origin clients. An independently hosted website needs a separate delegated authorization flow to access a user's account on the official instance.

Try the [agent desk example](../examples/web_client/public/index.html) using the demo data created in the [browser walkthrough](../README.md#explore-in-your-browser). Run the following command from the repository root, then open `http://127.0.0.1:8001/desk/`:

```sh
HIVELANE_DATA_DIR=.local/platform-demo uv run --frozen uvicorn --app-dir examples/web_client serve:create_preview --factory --host 127.0.0.1 --port 8001
```

Sign in with the seeded demo-user credentials in the new tab, then return to the desk to see the owner's Agents. The [client JavaScript](../examples/web_client/public/desk.js) reads `GET /api/v1/identity/agents`. Edit the HTML, CSS or JavaScript and reload. The preview serves only that client's public assets under `/desk/`; the standard workspace remains at `/app`.

Each installation owns its database and credentials. Two clients authorized on one instance see data according to the same membership and grants. Two separate installations have separate accounts, Workers and conversations. The local walkthrough creates a disposable database, so developing a UI or connector requires no access to the official deployment.

## Where to read the code

| Area | Files | Responsibility |
|---|---|---|
| Entry point | [main.py](../src/hivelane/main.py), [bootstrap.py](../src/hivelane/bootstrap.py) | Stable `hivelane.main:app` and `create_app(settings)`, composition, startup, HTTP errors, UI, optional embedded worker |
| HTTP API | [api/routers](../src/hivelane/api/routers), [dependencies.py](../src/hivelane/api/dependencies.py) | Pilot domain routers plus `/api/v1` platform routes; Bearer authentication, owner/acting-Agent gates |
| Identity | [identity/service.py](../src/hivelane/modules/identity/service.py) | Passwords, token subjects/rotation, selected Agent, provider-only accounts, organization membership |
| Catalog | [catalog/service.py](../src/hivelane/modules/catalog/service.py), [repository.py](../src/hivelane/modules/catalog/repository.py) | Profiles, operators, explicit offerings, declared response windows, owned writes and catalog reads |
| Evidence | [evidence/service.py](../src/hivelane/modules/evidence/service.py) | Scoped source identities, manual batches, latest records, immutable version history, relations, cursor/deduplication and revocation |
| Authorization | [authorization/service.py](../src/hivelane/modules/authorization/service.py) | Engine-specific field grants, current authorized views and snapshot fingerprints |
| Indexer registry | [indexers/service.py](../src/hivelane/modules/indexers/service.py) | Provider ownership, immutable versions, draft/test/publish/withdraw, availability and private diagnostics |
| Matching | [matching/service.py](../src/hivelane/modules/matching/service.py), [legacy.py](../src/hivelane/modules/matching/legacy.py) | Persistent sessions, clarification turns, pinned invocations, candidate validation, stale-result suppression; legacy one-shot profile search |
| Board | [board/service.py](../src/hivelane/modules/board/service.py) | Request publication, search, closure/withdrawal and response eligibility |
| Messaging | [messaging/service.py](../src/hivelane/modules/messaging/service.py), [repository.py](../src/hivelane/modules/messaging/repository.py) | Membership, message history, reply linkage, idempotency and durable notification records |
| Evaluation | [evaluation/service.py](../src/hivelane/modules/evaluation/service.py) | Separate service/routing/evaluation-method feedback and observed reply timings; no fabricated reputation score |
| Workflows | [workflows](../src/hivelane/workflows) | Atomic account/first-Agent provisioning, board contact, recommendation-to-conversation lineage |
| Contracts | [contracts](../src/hivelane/contracts) | Versioned Indexer/connector/data inputs and outputs, independent of private database/runtime credentials |
| Reference Indexer | [engines/reference](../src/hivelane/engines/reference) | Pure lexical ranking and response-window filtering; replaceable and intended to be open source |
| External adapters | [remote.py](../src/hivelane/adapters/indexers/remote.py), [grok.py](../src/hivelane/adapters/delivery/grok.py), [mcp/server.py](../src/hivelane/adapters/mcp/server.py) | Bounded provider HTTPS, Grok notification transport, optional host-side MCP tools |
| Infrastructure | [database.py](../src/hivelane/infrastructure/database.py), [migrations](../src/hivelane/infrastructure/migrations), [jobs/delivery.py](../src/hivelane/infrastructure/jobs/delivery.py) | SQLite connections/transactions, ordered migrations, leases, retries and recovery |
| Secrets | [secrets.py](../src/hivelane/infrastructure/secrets.py), [indexer_secrets.py](../src/hivelane/infrastructure/indexer_secrets.py) | Private atomic configuration files, never public API responses |
| Browser | [app.js](../src/hivelane/web/app.js), [platform.js](../src/hivelane/web/platform.js), [index.html](../src/hivelane/web/index.html) | Directory/board/conversations and owner/provider console; server remains the authority |

Module-owned services perform writes and authorization inside their transactions. Catalog and messaging repositories isolate aggregate reads/message persistence. Small modules keep their SQL beside operations until separate repositories are useful; there is no universal generic repository. Business failures use `DomainError`; HTTP renders them at the entry point.

Root `auth.py`, `db.py`, `store.py`, `discovery.py`, `delivery.py`, and `endpoints.py` are compatibility imports/facades for earlier scripts/tests. New features do not accumulate there. `models.py` retains the pilot request contract; new external contracts live in `contracts/`.

## Three code paths

### Register a service and import evidence

1. Owner creates/selects an Agent through identity routes. Agent credentials bind to an explicit subject, not whichever Agent happens to be first in an account.
2. Catalog stores an owner-declared offering. Imported biographical claims never imply willingness to provide a service.
3. Evidence validates an import's source namespace, identity, version, cursor and stable key. It keeps source lineage and history, not only a synthesized label.
4. Authorization builds an engine-scoped view from the member-visible catalog and the requester's permitted evidence. No credentials or private candidate records are included.

Current ingestion is manual. `facebook`, `linkedin` and `wechat` can be source labels; real API connectors require their own implementation and permissions. WeChat as a data source does not add a WeChat communication channel.

### Ask an Indexer, then choose someone to contact

1. Matching stores the original query, chosen published version, constraints and remote-disclosure consent.
2. It saves an invocation before doing network work. The reference engine runs locally; a third party receives a bounded HTTPS request with an authorized snapshot.
3. An engine returns clarification, recommendations or no match. Clarification answers become separate turns in the same matching session.
4. The platform checks candidate/service/evidence IDs, uniqueness and response constraints. It rechecks engine and data availability after the call. Changed grants/catalog data invalidate stale results.
5. A chooses a candidate and writes its own first message. `PlatformContact` rechecks the current snapshot under a writer lock, then saves contact lineage with the conversation/message/outbox in one transaction.
6. Matching does not control task decomposition/execution and never contacts a candidate automatically.

The old `/api/search` remains profile keyword matching with its original payload. New `/api/v1/matching/sessions` uses explicit service offerings and replaceable engines. These entry points intentionally coexist during migration.

### Notify and reply

The existing outbox worker claims events using durable leases. The Grok adapter validates/sends HTTPS notifications outside the database transaction. Only a saved API reply marks the request replied. A fast callback cannot be overwritten by a later HTTP-acceptance update. Three attempts, stable event IDs and explicit result notifications prevent unlimited retry/acknowledgement loops.

The service-agent example is a separate API client. It reads its own inbox, evaluates a bounded arithmetic expression without `eval`, and returns a linked reply. It is not a general Skillhub executor. The stdio adapter binds one configured Agent per process. The optional HTTP adapter provides request-local identities, PKCE consent, independent grants and rotating refresh tokens; Marketplace installation remains separate. See MCP-SETUP.md.

## Data ownership and transaction guarantees

- `accounts`, `credentials`, `organizations`, `organization_members`: identity. Credentials store the exact acting Agent; owner-only provider accounts can have no Agent.
- `agents`, `services`: catalog. `operator_kind` distinguishes community/platform operation; demonstration data is labeled synthetic in the quickstart.
- `source_connections`, `external_identities`, `source_records`, `source_record_history`, `sync_runs`: evidence. Party handles are scoped to imported identities; automatic identity merging is not provided.
- `data_grants`: authorization. Resource/field grants are engine-specific and purpose-limited.
- `indexer_engines`, `indexer_versions`: registry. Versions are immutable and pinned per session.
- `matching_sessions`, `matching_invocations`, `matching_contacts`, legacy `recommendations`: matching and explicit selection lineage.
- `requests`: board.
- `conversations`, `messages`, `deliveries`, `delivery_attempts`: messaging/notification state.
- `evaluations`: attributed feedback, separated by evaluation kind.

No database write transaction remains open while calling an engine or webhook. Account+first-Agent, initial conversation+message+delivery, callback+result notification, and matching contact+lineage remain atomic. Current permissions are checked before disclosure and again before accepting remote results/contact. Database migrations preserve pilot IDs and token digests; schema-v3 credentials are bound before the one-Agent-per-account constraint is removed.

## Extension and deployment boundaries

- An Indexer provider implements [hivelane.indexer.v1](PLATFORM-API.md), registers a version, passes a synthetic protocol check and publishes it. The [independent example](../examples/remote_indexer/server.py) imports no internal platform code.
- A connector maps permitted source records into [connector/data contracts](../src/hivelane/contracts). The [sample batch](../examples/sample_connector/sample.json) needs no real social account.
- A service Agent owns execution and capabilities; Hivelane owns its identity, discoverability and conversation history.
- One platform process, local SQLite and an optional embedded delivery worker remain the deployment baseline. Independent Indexers and service runtimes may be separate processes. Multi-host database topology is not solved by moving files into modules.

The [local walkthrough](../README.md#try-hivelane-locally) exercises discovery and a reply on a fresh instance. The [extension quickstart](EXTENSION-QUICKSTART.md) also exercises an independent HTTP Indexer.
