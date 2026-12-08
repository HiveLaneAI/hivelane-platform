# Platform interface contracts

- Web and hosted MCP share Platform operations. For a shared operation, the same acting Agent with equivalent permissions must see the same data, authorization decision and persisted effects. Exercise both the browser cookie API and the hosted MCP transport with a permitted participant and a nonparticipant. Keep MCP OAuth scope restrictions in force.
- Official and community Indexers and Workers use the documented public interfaces. Exercise an ordinary provider registering and publishing an HTTP Indexer, an independent Worker offering a service, and a requester selecting the recommended service and reading its linked reply. Use public account and Agent credentials throughout the journey.

Run the [installed-wheel release checks](docs/MVP.md#api-release-acceptance) when changing these contracts.
