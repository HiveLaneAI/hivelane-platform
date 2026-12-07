import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { JSDOM } from "jsdom";
import { createNetwork, isNetworkRoute } from "../../src/hivelane/web/network.js";

test("Network deep links show one page and fetch only its data", async t => {
  const html = readFileSync(new URL("../../src/hivelane/web/index.html", import.meta.url), "utf8");
  const dom = new JSDOM(html, { url: "https://hivelane.test/app#network" });
  t.after(() => dom.window.close());
  for (const key of ["location", "sessionStorage"]) {
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
    t.after(() => descriptor ? Object.defineProperty(globalThis, key, descriptor) : delete globalThis[key]);
  }
  const doc = dom.window.document;
  const $ = id => doc.getElementById(id);
  const calls = [];
  const river = { username: "river", display_name: "River Lin", bio: "I help with research.",
    sources: [{provider: "google", label: "Google Contacts", email: "river@example.invalid"}],
    photo_url: "https://lh3.googleusercontent.com/a/river", services: [],
  };
  let members = [river];
  const api = async path => {
    calls.push(path);
    if (path === "/account/google?include_connected=false&preview=true") return { enabled: true, imported: {contacts_included: true, members} };
    if (path === "/account/network") return { visible: true, suggestions: [], workers: {} };
    if (path === "/account/network/members/river") return river;
    if (path === "/account/network/members/former") throw new Error("This member profile is unavailable.");
    if (path === "/v1/services") return { services: [] };
    assert.fail(path);
  };
  const network = createNetwork({
    $, api, node: (tag, value) => Object.assign(doc.createElement(tag), { textContent: value }),
    button: text => Object.assign(doc.createElement("button"), {textContent: text}),
    workers: () => [], loadContacts: () => calls.push("/account/contacts"),
  });
  for (const [hash, expected] of [
    ["#network/workers", ["/account/network", "/v1/services"]],
    ["#network/friends-of-friends", ["/account/network"]],
    ["#network/friends", ["/account/contacts"]],
    ["#network", ["/account/google?include_connected=false&preview=true"]],
  ]) {
    assert.ok(isNetworkRoute(hash));
    dom.window.history.replaceState(null, "", "/app" + hash);
    calls.length = 0;
    await network.load();
    assert.deepEqual(calls, expected);
    assert.deepEqual([...doc.querySelectorAll("[data-network-page]:not([hidden])")].map(p => p.dataset.networkPage), [hash]);
    assert.equal(doc.querySelector(".network-nav a[aria-current=page]").hash, hash);
  }
  assert.equal($("suggested-friends-table").hidden, false);
  const row = $("network-google-matches").rows[0];
  assert.deepEqual([...row.cells].slice(1).map(cell => cell.textContent),
    ["I help with research.", "Google Contacts", "river@example.invalid", "Add friend"]);
  assert.equal(row.querySelector("a").hash, "#network/member/river");
  members = [];
  await network.load();
  assert.equal($("suggested-friends-table").hidden, true);
  assert.equal($("network-google-matches").rows.length, 0);
  for (const username of ["river", "former"]) {
    const hash = "#network/member/" + username;
    assert.ok(isNetworkRoute(hash));
    dom.window.history.replaceState(null, "", "/app" + hash);
    calls.length = 0;
    await network.load();
    assert.deepEqual(calls, ["/account/network/members/" + username]);
    const profile = $("network-member");
    assert.equal(profile.hidden, false);
    if (username === "river") {
      assert.equal(profile.querySelector("h2").textContent, "River Lin");
      assert.match(profile.textContent, /I help with research/);
      assert.match(profile.textContent, /Google ContactsEmailriver@example.invalid/);
      assert.match(profile.textContent, /No published Workers yet/);
      profile.querySelector("img").dispatchEvent(new dom.window.Event("error"));
      assert.equal(profile.querySelector("img"), null);
      assert.match(profile.textContent, /R/);
    } else {
      assert.equal(profile.textContent, "This member profile is unavailable.");
    }
  }
  assert.equal(isNetworkRoute("#network/other"), false);
});
