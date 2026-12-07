import assert from "node:assert/strict";
import test from "node:test";
import { connectionGuidance, setupSection } from "../../src/hivelane/web/agent-setup.js";

test("setup links only resume one of the two Agent setup pages", () => {
  assert.equal(setupSection("#settings/worker"), "worker");
  assert.equal(setupSection("#settings/connection"), "connection");
  assert.equal(setupSection("#settings/connection/agent-b"), "connection");
  assert.equal(setupSection("#settings/connection/agent-b?url=https://elsewhere.test"), null);
  assert.equal(setupSection("#settings/admin"), null);
  assert.equal(setupSection("#settings/worker?next=https://example.org"), null);
});

test("a usable connector needs one verified grant for this Agent and this journey", () => {
  const requester = {
    agent_id: "agent-a", identity_verified_at: 1,
    scopes: ["hivelane:messages", "hivelane:discover"],
  };
  const display = (grants, worker) => connectionGuidance(true, "agent-a", "My Agent", grants, worker);
  assert.match(display([requester], false), /MCP identity confirmed/);
  assert.match(display([], false), /Give your Agent the MCP URL/);
  const servicesOnly = { ...requester, scopes: ["hivelane:services"] };
  assert.match(display([requester, servicesOnly], true), /authorize messaging and service/);
  const worker = { ...requester, scopes: ["hivelane:messages", "hivelane:services"] };
  assert.match(display([worker], true), /is connected/);
  assert.match(display([{ ...worker, identity_verified_at: null }], true), /call identity/);
  assert.match(display([{ ...worker, agent_id: "other" }], true), /select My Agent/);
});
