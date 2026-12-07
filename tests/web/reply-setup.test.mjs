import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { JSDOM } from "jsdom";
import { createDeliverySettings } from "../../src/hivelane/web/delivery-settings.js";

test("saving requester credentials once follows the round trip without a manual test", async t => {
  const html = readFileSync(new URL("../../src/hivelane/web/index.html", import.meta.url), "utf8");
  const dom = new JSDOM(html);
  t.after(() => dom.window.close());
  const doc = dom.window.document;
  const $ = id => doc.getElementById(id);
  const part = name => $("reply-settings").querySelector(`[data-delivery="${name}"]`);
  const originalFormData = globalThis.FormData;
  globalThis.FormData = dom.window.FormData;
  t.after(() => { globalThis.FormData = originalFormData; });
  const timers = [];
  t.mock.method(globalThis, "setTimeout", callback => { timers.push(callback); return callback; });
  t.mock.method(globalThis, "clearTimeout", callback => {
    const index = timers.indexOf(callback);
    if (index >= 0) timers.splice(index, 1);
  });
  let job, saved = false;
  let result = { state: "configure", communication_ready: false };
  const api = async (path, method, body) => {
    if (path.endsWith("/check")) {
      assert.equal(method, "GET");
      return result;
    }
    assert.equal(path, "/bot/reply-webhook/agent-b");
    if (method === "PUT") {
      assert.deepEqual(body, { url: "https://example.test/inbox", token: "test-only", enabled: true });
      assert.ok(!saved);
      saved = true;
      result = {state: "pending", communication_ready: false};
    }
    return { url: saved ? "https://example.test/inbox" : "", key_saved: saved, configured: saved, enabled: saved };
  };
  const delivery = createDeliverySettings({ $, api, notice() {}, run: action => (job = action()) });
  await delivery.mount($("reply-settings"), { name: "My Agent", agentId: "agent-b", role: "reply" });
  assert.ok(part("instructions").hidden);
  assert.ok(part("test").hidden);
  part("form").elements.url.value = "https://example.test/inbox";
  part("form").elements.token.value = "test-only";
  part("form").dispatchEvent(new dom.window.Event("submit", {cancelable: true}));
  await job;
  assert.equal(part("form").elements.token.value, "");
  assert.ok(part("form").hidden);
  assert.equal(part("status").textContent, "Verifying");
  for (const [state, communication_ready, label] of [
    ["accepted", false, "Waiting for reply"], ["verified", false, "Awaiting MCP identity"],
    ["verified", true, "Communication ready"],
  ]) {
    result = { state, communication_ready };
    assert.equal(timers.length, 1);
    await timers.shift()();
    assert.equal(part("status").textContent, label);
    assert.ok(part("test").hidden);
  }
  assert.equal(timers.length, 0);
  result = { state: "timed_out", communication_ready: false };
  await delivery.mount($("reply-settings"), { name: "My Agent", agentId: "agent-b", role: "reply" });
  assert.equal(part("status").textContent, "Verification timed out");
  assert.ok(!part("test").hidden);
  part("edit").click();
  const { url, token } = part("form").elements;
  assert.ok(!token.required);
  url.value = "https://example.test/another-routine";
  url.dispatchEvent(new dom.window.Event("input"));
  assert.ok(token.validity.valueMissing);
  url.value = "https://example.test/inbox";
  url.dispatchEvent(new dom.window.Event("input"));
  assert.ok(!token.required);
  delivery.clear();
});
