"use strict";
import { createPlatformConsole } from "./platform.js";
import { connectionGuidance, replySetupAgent, setupSection } from "./agent-setup.js";
import { createAdmin } from "./admin.js";
import { createBrowserAccess } from "./browser-access.js";
import { createCommunity } from "./community.js";
import { createDeliverySettings } from "./delivery-settings.js";
import { startLiveUpdates } from "./live-updates.js";
import { createNetwork, isNetworkRoute } from "./network.js";
import { createRichTextRenderer } from "./rich-text.js";
const $ = (id) => document.getElementById(id);
const richText = createRichTextRenderer(window);
const state = {
  authEpoch: 0,
  me: null,
  agents: [],
  ownedAgents: [],
  recommendation: null,
  contact: null,
  conversation: null,
  edit: null,
  tab: "agents",
  settings: "connection",
  workerVerified: false,
  serviceOfferings: [],
  matchingSession: null,
  messageCursor: 0,
  messageIds: new Set(),
  conversationVersion: 0,
  unreadMessages: 0,
};
let stopLive = null, messageJob = null;
let settingsVersion = 0;
function stopUpdates() { if (stopLive) stopLive(); stopLive = null; }
function updateLive() {
  if (!state.me?.agent_id || state.tab !== "conversations" || document.hidden) { stopUpdates(); return; }
  if (stopLive) return;
  const epoch = state.authEpoch;
  stopLive = startLiveUpdates({
    onStatus: text => { if (epoch === state.authEpoch) $("live-status").textContent = text; },
    onExpired: () => {
      if (epoch !== state.authEpoch) return;
      state.authEpoch += 1; showLogin(); notice("Your session ended. Please sign in again.");
    },
    onEvent: async (type, data) => {
      if (epoch !== state.authEpoch) return;
      if (type === "ready" && data.agent_id !== state.me.agent_id) {
        state.authEpoch += 1; stopUpdates(); await entered(); return;
      }
      if (type === "heartbeat") { await loadDeliveries(); return; }
      await loadConversations();
      await loadMessages();
    },
  });
}
document.addEventListener("visibilitychange", () => {
  updateLive();
  if (!document.hidden && state.me && !state.me.must_change_password) {
    api("/auth/session").then(session => {
      if (session.authenticated && state.tab === "network" && location.hash === "#network") {
        return network.load();
      }
    }).catch(() => {});
  }
});
window.addEventListener("online", () => { stopUpdates(); updateLive(); });
window.addEventListener("pagehide", stopUpdates);
window.addEventListener("pageshow", updateLive);
function notice(text = "", error = false) {
  $("notice").textContent = text;
  $("notice").classList.toggle("error", error);
}
async function api(path, method = "GET", body, responseType = "json") {
  const requestEpoch = state.authEpoch;
  const headers = { "X-Hivelane-Client": "browser" };
  const multipart = body instanceof FormData;
  if (body !== undefined && !multipart) headers["Content-Type"] = "application/json";
  const response = await fetch("/api" + path, {
    method,
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : multipart ? body : JSON.stringify(body),
  });
  if (state.authEpoch !== requestEpoch) throw new Error("Your sign-in state changed. Please try again.");
  if (!response.ok) {
    let data;
    try {
      data = await response.json();
    } catch {
      data = { detail: "The request could not be completed" };
    }
    if (state.authEpoch !== requestEpoch) throw new Error("Your sign-in state changed. Please try again.");
    if (response.status === 401 && path != "/auth/login") {
      state.authEpoch += 1;
      showLogin();
    }
    const error = new Error(
      typeof data.detail === "string"
        ? data.detail
        : "Invalid input. Check field lengths and URLs.",
    );
    error.status = response.status;
    throw error;
  }
  const result = response.status === 204 ? null : responseType === "blob" ? await response.blob() : await response.json();
  if (state.authEpoch !== requestEpoch) throw new Error("Your sign-in state changed. Please try again.");
  return result;
}
function node(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function button(text, action, cls) {
  const b = node("button", text, cls);
  b.type = "button";
  b.onclick = () => run(action, b);
  return b;
}
async function run(action, control) {
  if (control) control.disabled = true;
  try {
    await action();
  } catch (e) {
    notice(e.message, true);
  } finally {
    if (control) control.disabled = false;
  }
}
function form(id, action) {
  $(id).onsubmit = (event) => {
    event.preventDefault();
    run(
      () => action(Object.fromEntries(new FormData($(id)))),
      $(id).querySelector('button[type="submit"], button:not([type])'),
    );
  };
}
function name(id) {
  return state.ownedAgents.find((a) => a.id === id)?.name
    || state.agents.find((a) => a.id === id)?.name || "Agent";
}
function showLogin() {
  stopUpdates();
  delivery.clear();
  settingsVersion += 1;
  $("session-loading").hidden = true;
  state.me = null;
  state.matchingSession = null;
  $("clarify-form").hidden = true;
  for (const id of ["owned-agents","owned-services","source-list","grant-list","provider-list"]) $(id).replaceChildren();
  $("provider-diagnostics").textContent = "";
  for (const id of ["version-form","import-form"]) $(id).reset();
  state.agents = [];
  state.ownedAgents = [];
  state.serviceOfferings = [];
  state.workerVerified = false;
  state.conversation = null;
  state.conversationVersion += 1;
  state.messageCursor = 0;
  state.messageIds.clear();
  state.unreadMessages = 0;
  $("new-messages").hidden = true;
  state.recommendation = null;
  state.contact = null;
  state.edit = null;
  state.tab = "agents";
  $("identity").textContent = "";
  $("account-menu").open = false;
  $("account-menu").hidden = true;
  $("app-nav").hidden = true;
  $("admin-menu").hidden = true;
  admin.clear();
  $("workspace").hidden = true;
  $("password-panel").hidden = true;
  $("login-panel").hidden = false;
  $("welcome-panel").hidden = true;
  access.reset();
  community.clearFacebook();
  community.clearGoogle();
  network.clear();
  for (const id of ["worker-delivery", "reply-settings", "contacts-list", "profile-link-list", "featured-services"]) $(id).replaceChildren();
  $("browse-services").hidden = false;
  delete $("engine-choice").dataset.loaded;
  if (location.pathname === "/app") {
    history.replaceState(null, "", "/sign-in" + profileDestination());
  }
  $("token-value").value = "";
  $("token-owner").textContent = "";
  $("mcp-url").value = "";
  $("mcp-prompt").value = "";
  $("mcp-connections").replaceChildren();
  $("login-submit").disabled = !["http:", "https:"].includes(
    window.location.protocol,
  );
  $("token-result").hidden = true;
  $("hide-token").hidden = true;
  $("contact-dialog").close();
  $("service-detail").close();
  for (const id of [
    "agent-list",
    "request-list",
    "conversation-list",
    "message-list",
    "delivery-list",
  ])
    $(id).replaceChildren();
  for (const id of [
    "profile-form",
    "post-form",
    "contact-form",
    "message-form",
    "password-form",
    "search-form",
    "board-search",
    "account-profile-form",
    "profile-link-form",
    "friend-request-form",
  ])
    $(id).reset();
  delete $("message-form").dataset.key;
  $("message-form").hidden = true;
  $("delivery-panel").hidden = true;
  $("search-context").hidden = true;
  $("discovery-results").hidden = true;
  $("conversation-empty").hidden = false;
  $("conversation-count").textContent = "";
  $("conversation-title").textContent = "Choose a conversation";
  $("chat-context").textContent = "";
  resetPost();
  const accountHint = new URL(window.location.href).searchParams.get("account");
  if (accountHint && /^[a-z0-9][a-z0-9_.-]{2,63}$/.test(accountHint)) {
    $("login-form").elements.username.value = accountHint;
  }
}
async function entered() {
  stopUpdates();
  const previousAgent = state.me?.agent_id;
  state.me = await api("/me");
  $("session-loading").hidden = true;
  if (previousAgent !== state.me.agent_id) {
    delivery.clear();
    state.workerVerified = false;
    $("service-form").reset();
    $("service-form").elements.id.value = "";
    $("profile-form").reset();
      $("token-value").value = "";
    $("token-result").hidden = true;
    $("hide-token").hidden = true;
    state.conversation = null; state.contact = null; state.edit = null;
    state.conversationVersion += 1; state.messageCursor = 0; state.messageIds.clear();
    $("new-messages").hidden = true;
    $("message-list").replaceChildren(); $("delivery-list").replaceChildren();
    $("message-form").hidden = true; $("delivery-panel").hidden = true;
    $("conversation-empty").hidden = false;
    $("conversation-title").textContent = "Choose a conversation";
    $("chat-context").textContent = "";
    $("contact-dialog").close();
  }
  $("login-panel").hidden = true;
  $("identity").textContent = state.me.username;
  $("account-menu").hidden = false;
  $("account-menu").querySelector('[data-tab="settings"]').hidden = !!state.me.must_change_password;
  $("password-panel").hidden = !state.me.must_change_password;
  $("workspace").hidden = !!state.me.must_change_password;
  $("app-nav").hidden = !!state.me.must_change_password;
  if (state.me.must_change_password) return;
  state.matchingSession = null;
  $("clarify-form").hidden = true;
  $("agent-settings").hidden = !state.me.agent_id;
  for (const item of document.querySelectorAll("[data-tab]")) {
    item.disabled = !state.me.agent_id && !["settings", "admin", "network"].includes(item.dataset.tab);
  }
  const [access] = await Promise.all([api("/admin/access"), platform.load(), community.loadProfile()]);
  $("admin-menu").hidden = !access.allowed;
  if (!access.allowed && state.tab === "admin") state.tab = "agents";
  if (!state.me.agent_id) {
    if (state.tab === "network") {
      tab("network");
      await network.load();
      return;
    }
    const section = state.tab === "settings" ? state.settings : "indexers";
    tab("settings");
    await openSettings(section);
    return;
  }
  $("token-owner").textContent = `Hivelane identity: ${state.me.username} (${state.me.agent_id}).`;
  state.recommendation = null;
  $("search-context").hidden = true;
  state.agents = [];
  let offset = 0;
  while (true) {
    const page = (await api("/agents?limit=100&offset=" + offset)).agents;
    state.agents.push(...page);
    if (page.length < 100) break;
    offset += 100;
  }
  const mine = state.ownedAgents.find((a) => a.id === state.me.agent_id);
  if (mine) {
    const f = $("profile-form");
    f.elements.name.value = mine.name;
    f.elements.expertise.value = mine.expertise || "";
    f.elements.tags.value = (mine.tags || []).join(", ");
    f.elements.sources.value = (mine.sources || []).join("\n");
  }
  renderFeatured();
  $("agent-list").replaceChildren();
  $("discovery-results").hidden = true;
  await Promise.all([loadBoard(), loadConversations()]);
  tab(state.tab);
  if (state.tab === "settings") await openSettings(state.settings);
  if (state.tab === "network") await network.load();
  window.scrollTo({ top: 0 });
  notice();
}
async function completeLogin({ registered = false } = {}) {
  state.authEpoch += 1;
  const resume = returnToConsent();
  if (resume) {
    if (!(await api("/me")).must_change_password) return location.assign(resume);
  } else prepareWorkspace();
  await entered();
  if (registered && state.me && !state.me.must_change_password && state.tab === "agents") showWelcome();
}
function showWelcome() {
  $("workspace").hidden = true;
  $("app-nav").hidden = true;
  $("account-menu").hidden = true;
  $("welcome-name").textContent = "Welcome, " + $("identity").textContent;
  $("welcome-panel").hidden = false;
  $("welcome-requester").focus();
}
function returnToConsent() {
  const next = new URLSearchParams(location.search).get("return_to");
  return next && /^\/oauth\/consent\?request=[A-Za-z0-9_-]{20,100}$/.test(next) ? next : null;
}
function profileDestination() {
  return (isNetworkRoute(location.hash) || setupSection(location.hash) || ["#welcome", "#facebook-imported", "#google-imported", "#profile-sources"].includes(location.hash))
    ? location.hash : "";
}
function prepareWorkspace() {
  const profile = profileDestination();
  if (isNetworkRoute(profile)) state.tab = "network";
  else if (profile && profile !== "#welcome") {
    state.tab = "settings";
    state.settings = setupSection(profile) || "profile";
  }
  history.replaceState(null, "", isNetworkRoute(profile) || setupSection(profile) ? "/app" + profile : "/app");
  return profile;
}
function leaveWelcome() {
  $("welcome-panel").hidden = true;
  $("workspace").hidden = false;
  $("app-nav").hidden = false;
  $("account-menu").hidden = false;
}
$("welcome-find").onclick = () => { leaveWelcome(); tab("agents"); };
async function openAgentSetup(section) {
  leaveWelcome();
  tab("settings");
  await openSettings(section);
  if (state.tab === "settings" && state.settings === section) {
    if (section === "connection" && !$("copy-mcp-url").disabled) $("copy-mcp-url").focus();
    else $("settings-" + section).querySelector("h2").focus();
  }
}
$("welcome-requester").onclick = () => run(() => openAgentSetup("connection"));
$("welcome-worker").onclick = () => run(() => openAgentSetup("worker"));
$("delegate-task").onclick = () => run(() => openAgentSetup("connection"));
$("welcome-contacts").onclick = () => run(async () => {
  leaveWelcome();
  await openNetwork();
  $("friend-request-form").elements.target.focus();
});
form("password-form", async (data) => {
  await api("/auth/password", "POST", data);
  $("password-form").reset();
  await completeLogin();
});
$("logout").onclick = () =>
  run(async () => {
    await api("/auth/session", "DELETE");
    state.authEpoch += 1;
    delivery.clear();
    location.assign("/");
  });
document.addEventListener("click", event => {
  const menu = $("account-menu");
  if (menu.open && !menu.contains(event.target)) menu.open = false;
});
$("account-menu").addEventListener("keydown", event => {
  if (event.key === "Escape") {
    $("account-menu").open = false;
    $("account-menu").querySelector("summary").focus();
  }
});
function tab(value) {
  $("account-menu").open = false;
  if (state.tab !== value) notice();
  if (value !== "settings") { delivery.clear(); settingsVersion += 1; }
  state.tab = value;
  if (value === "network" && !isNetworkRoute(location.hash)) history.replaceState(null, "", "/app#network");
  if (value !== "network" && isNetworkRoute(location.hash)) history.replaceState(null, "", "/app");
  if (value !== "settings" && setupSection(location.hash)) history.replaceState(null, "", "/app");
  for (const item of document.querySelectorAll("[data-tab]")) {
    item.classList.toggle("active", item.dataset.tab === value);
    if (item.dataset.tab === value) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  for (const item of document.querySelectorAll(".tab"))
    item.hidden = item.id !== "tab-" + value;
  updateLive();
  window.scrollTo({ top: 0 });
}
$("matching-toggle").onclick = () => {
  const panel = $("matching-options");
  panel.hidden = !panel.hidden;
  $("matching-toggle").setAttribute("aria-expanded", String(!panel.hidden));
};
function updateMatchingConsent() {
  const choice = $("engine-choice").value;
  $("match-consent").checked = false;
  $("match-consent-label").hidden = choice === "legacy" || choice.startsWith("reference|");
}
$("engine-choice").onchange = updateMatchingConsent;

async function loadMcp(version = settingsVersion) {
  const worker = state.settings === "worker";
  $(worker ? "worker-connector" : "requester-connector").append($("connector-card"));
  $("refresh-mcp").hidden = worker;
  $("copy-mcp-prompt").hidden = !worker;
  $("worker-mcp-instructions").hidden = !worker;
  const replies = $("reply-settings");
  delivery.clear(replies);
  replies.replaceChildren();
  $("copy-mcp-url").disabled = true;
  $("copy-mcp-prompt").disabled = true;
  $("mcp-url").value = "";
  $("mcp-prompt").value = "";
  $("mcp-status").textContent = "Checking this Agent’s connection…";
  const list = $("mcp-connections");
  list.replaceChildren();
  const config = await api("/mcp/config");
  if (version !== settingsVersion) return;
  const data = config.enabled ? await api("/auth/connections") : { connections: [] };
  if (version !== settingsVersion) return;
  const target = worker ? null : replySetupAgent(location.hash);
  const agentId = target || state.me.agent_id;
  const agentName = name(agentId);
  const selected = agentId ? `Use the Hivelane identity ${agentName} (${agentId}).` : "";
  $("mcp-prompt").value = worker && config.enabled && agentId
    ? [config.worker_setup_prompt, selected].join(" ") : "";
  $("mcp-url").value = config.server_url || "";
  $("copy-mcp-url").disabled = !config.enabled;
  $("copy-mcp-prompt").disabled = !$("mcp-prompt").value;
  const agents = new Map();
  if (agentId && (agentId === state.me.agent_id || state.ownedAgents.some(agent => agent.id === agentId && agent.active))) {
    agents.set(agentId, name(agentId));
  }
  function showGrants(connections) {
    $("mcp-status").textContent = connectionGuidance(config.enabled, agentId, agentName, connections, worker);
    list.replaceChildren();
    for (const connection of connections) {
      if ((worker || target) && connection.agent_id !== agentId) continue;
      const row = node("article", undefined, "card");
      const header = node("div", undefined, "section-heading compact");
      const badge = node("span", connection.identity_verified_at ? "Identity confirmed" : "Awaiting identity check", "status-badge");
      if (connection.identity_verified_at) badge.dataset.status = "good";
      header.append(node("h3", connection.client_name), badge);
      row.append(header, node("p", "Acting as " + connection.agent_name));
      const permissions = connection.scopes.map(scope => config.scopes[scope] || scope);
      if (connection.manage_reply_notifications) permissions.push("Set up and test reply notifications");
      row.append(node("p", permissions.join(" · "), "muted"));
      const revoke = node("button", "Revoke connection");
      revoke.type = "button";
      revoke.onclick = () => run(async () => {
        await api("/auth/connections/" + encodeURIComponent(connection.id), "DELETE");
        if (version !== settingsVersion) return;
        await openSettings(state.settings);
        notice("MCP connection revoked.");
      });
      row.append(revoke);
      list.append(row);
    }
  }
  showGrants(data.connections);
  if (worker) return;
  for (const connection of data.connections) {
    if ((!target || connection.agent_id === target) && connection.scopes.includes("hivelane:messages")) {
      agents.set(connection.agent_id, connection.agent_name);
    }
  }
  if (config.enabled && agentId) {
    let lastGrants = JSON.stringify(data.connections);
    const waitingForIdentity = connections => !connections.some(grant =>
      grant.agent_id === agentId && grant.identity_verified_at && grant.scopes.includes("hivelane:messages"));
    async function refreshIdentity() {
      if (version !== settingsVersion) return;
      if (!document.hidden) {
        const { connections } = await api("/auth/connections");
        if (version !== settingsVersion) return;
        const snapshot = JSON.stringify(connections);
        if (snapshot !== lastGrants) {
          showGrants(connections);
          lastGrants = snapshot;
        }
        if (!waitingForIdentity(connections)) return;
      }
      setTimeout(() => run(refreshIdentity), 5000);
    }
    if (waitingForIdentity(data.connections)) setTimeout(() => run(refreshIdentity), 5000);
  }
  if (!agents.size) {
    const empty = node("section", undefined, "card");
    empty.append(node("h3", "Reply notifications"), node("p", target ? "Sign in with the account that owns this Agent." : "Add an Agent to set up reply notifications.", "muted"));
    replies.append(empty);
  }
  await Promise.all([...agents].map(([agentId, name]) => {
    const host = node("div");
    replies.append(host);
    return delivery.mount(host, {
      agentId,
      name,
      role: "reply",
    });
  }));
}
$("refresh-mcp").onclick = () => run(() => openSettings("connection"), $("refresh-mcp"));
for (const [buttonId, fieldId, destination] of [
  ["copy-mcp-url", "mcp-url", "your Agent’s connector setup"],
  ["copy-mcp-prompt", "mcp-prompt", "your Agent chat"],
]) {
  $(buttonId).onclick = () => run(async () => {
    const field = $(fieldId);
    try {
      await navigator.clipboard.writeText(field.value);
      notice(`Copied. Paste it into ${destination}.`);
    } catch {
      const detail = field.closest("details");
      if (detail) detail.open = true;
      field.focus(); field.select();
      notice(document.execCommand("copy") ? "Copied." : "Copy the selected text.");
    }
  });
}
for (const item of document.querySelectorAll("[data-tab]"))
  item.onclick = () =>
    run(async () => {
      tab(item.dataset.tab);
      if (state.tab === "agents") renderFeatured();
      if (state.tab === "settings") await openSettings(state.settings);
      if (state.tab === "network") await network.load();
      if (state.tab === "admin") await admin.open("diagnostics");
      if (state.tab === "board") await loadBoard();
      if (state.tab === "conversations") {
        await loadConversations();
        await loadMessages();
      }
    }, item);
form("profile-form", async (data) => {
  await api("/agents/me", "PUT", {
    name: data.name,
    expertise: data.expertise,
    tags: data.tags
      .split(/[,，]/)
      .map((s) => s.trim())
      .filter(Boolean),
    sources: data.sources
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean),
  });
  await entered();
  notice("Profile updated. New searches will use these details.");
});
$("issue-token").onclick = () =>
  run(async () => {
    const data = await api("/auth/agent-token", "POST");
    $("token-value").value = data.access_token;
    $("token-result").hidden = false;
    $("hide-token").hidden = false;
    notice(
      `Agent token rotated for ${state.me.username}; the previous agent token is invalid. Verify the Bot identity before securely delivering it.`,
    );
  }, $("issue-token"));
$("hide-token").onclick = () => {
  $("token-value").value = "";
  $("token-result").hidden = true;
  $("hide-token").hidden = true;
};
function reasons(card) {
  return (card.reasons || [])
    .map(
      (r) =>
        typeof r === "string" ? r : ({ tags: "Tags", expertise: "Expertise", name: "Name" })[r.field] +
        ": " +
        r.matches.join(", "),
    )
    .join("; ");
}

async function openSettings(section) {
  const version = ++settingsVersion;
  state.settings = section;
  const hash = setupSection(location.hash) === section ? location.hash : "#settings/" + section;
  if (setupSection(hash) || setupSection(location.hash)) {
    history.replaceState(null, "", "/app" + (setupSection(hash) ? hash : ""));
  }
  delivery.clear();
  for (const item of document.querySelectorAll("[data-setting]")) {
    if (item.dataset.setting === section) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  for (const item of document.querySelectorAll(".settings-panel")) {
    item.hidden = item.id !== "settings-" + section;
  }
  if (section === "connection") await loadMcp(version);
  if (section === "profile") await Promise.all([
    community.loadProfile(), community.loadFacebook(), community.loadGoogle(), community.loadGoogleLink(),
    platform.load(),
  ]);
  if (section === "indexers") await platform.load();
  if (section === "worker") {
    await Promise.all([loadMcp(version), loadWorker(version)]);
  }
}
async function loadWorker(version) {
  $("worker-delivery").replaceChildren();
  await platform.load();
  if (version !== settingsVersion || !state.me?.agent_id) return;
  await delivery.mount($("worker-delivery"), {
    agentId: state.me.agent_id,
    name: name(state.me.agent_id),
    role: "worker",
    verified: passed => {
      state.workerVerified = passed;
      platform.updatePublication();
    },
  });
}
async function openNetwork() {
  if (location.hash !== "#network/friends") history.pushState(null, "", "/app#network/friends");
  tab("network");
  await network.load();
}
window.addEventListener("hashchange", () => {
  if (!state.me || state.me.must_change_password || $("workspace").hidden) return;
  if (isNetworkRoute(location.hash)) {
    tab("network");
    run(() => network.load());
  } else if (location.hash === "#profile-sources" || setupSection(location.hash)) {
    const section = setupSection(location.hash) || "profile";
    tab("settings");
    run(() => openSettings(section));
  } else if (!location.hash && state.tab === "network") {
    tab(state.me.agent_id ? "agents" : "settings");
    if (!state.me.agent_id) run(() => openSettings(state.settings));
  }
});
for (const item of document.querySelectorAll("[data-setting]")) {
  item.onclick = () => run(async () => {
    notice();
    await openSettings(item.dataset.setting);
    $("settings-" + state.settings).querySelector("h2").focus({ preventScroll: true });
  }, item);
}
$("refresh-platform").onclick = () => run(() => openSettings("worker"), $("refresh-platform"));

function renderFeatured() {
  const services = $("featured-services");
  services.replaceChildren();
  const available = state.serviceOfferings.filter(item =>
    item.active && item.description && item.agent_id !== state.me.agent_id,
  );
  available.sort((a, b) => Number(b.origin === "declared") - Number(a.origin === "declared"));
  for (const service of available) {
    const card = state.agents.find(agent => agent.id === service.agent_id);
    if (!card) continue;
    const tile = node("article", undefined, "card service-tile");
    const initials = node("span", service.name.slice(0, 2).toUpperCase(), "agent-avatar");
    initials.setAttribute("aria-hidden", "true");
    tile.append(initials, node("h3", service.name), node("p", service.description, "muted"),
      button("View service ↗", () => showService(card, service), "text-button"));
    services.append(tile);
    if (services.childElementCount === 3) break;
  }
  if (!services.childElementCount) services.append(node("p", "Browse listed Agent profiles in the directory.", "muted"));
}
function showService(card, service) {
  $("service-detail-heading").textContent = service?.name || card.name;
  $("service-detail-agent").textContent = card.name;
  $("service-detail-description").textContent = service?.description || card.expertise;
  $("service-detail-response").textContent = service?.response_seconds
    ? `Declared useful reply within ${Math.ceil(service.response_seconds / 60)} min`
    : "";
  $("service-detail-contact").hidden = !state.me.agent_id || state.ownedAgents.some(agent => agent.id === card.id);
  $("service-detail-contact").onclick = () => {
    $("service-detail").close();
    openContact(card);
    if (!state.recommendation && service) $("contact-form").elements.subject.value = service.name;
  };
  $("service-detail").showModal();
}
$("service-detail-close").onclick = () => $("service-detail").close();

function renderAgents(cards, mode = "matches") {
  $("discovery-results").hidden = mode === "clarification";
  $("browse-services").hidden = true;
  $("result-count").textContent = String(cards.length);
  $("results-heading").textContent = mode === "directory" ? "Agent directory" : "Matching agents";
  $("agent-list").replaceChildren();
  if (mode === "clarification") {
    $("clarify-form").scrollIntoView({ behavior: "smooth", block: "center" });
    return;
  }
  $("discovery-results").scrollIntoView({ behavior: "smooth", block: "start" });
  if (!cards.length) {
    $("agent-list").append(
      node("p", "No matching agents yet. Refine your request or browse all profiles.", "empty"),
    );
    return;
  }
  for (const card of cards) {
    const e = node("article", undefined, "card agent-card");
    const heading = node("div", undefined, "agent-card-heading");
    const avatar = node("span", card.name.trim().slice(0, 2).toUpperCase(), "agent-avatar");
    avatar.setAttribute("aria-hidden", "true");
    heading.append(avatar, node("h3", card.name, "agent-name"));
    e.append(
      heading,
      node("p", card.expertise || "No expertise provided yet", "muted"),
    );
    const tags = node("div");
    for (const tag of card.tags) tags.append(node("span", tag, "tag"));
    e.append(tags);
    if (card.reasons?.length) {
      const reason = node("div", undefined, "reasons");
      reason.append(node("strong", "Why this match"), node("p", reasons(card)));
      e.append(reason);
    }
    if (card.sources.length) {
      const sources = node("p");
      for (const url of card.sources) {
        const a = node("a", "Source ↗");
        a.href = url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        sources.append(a, document.createTextNode(" "));
      }
      e.append(sources);
    }
    const action = node("div", undefined, "agent-card-action");
    action.append(
      card.id === state.me.agent_id
        ? node("small", "Your agent")
        : button("Contact ↗", () => openContact(card), "primary"),
    );
    action.prepend(button("View service", () => showService(card)));
    e.append(action);
    $("agent-list").append(e);
  }
}
function showMatch(response) {
  state.matchingSession = response;
  const last = response.invocations.at(-1);
  $("clarify-form").hidden = last?.result?.outcome !== "clarification";
  $("clarify-question").textContent = last?.result?.question || "";
  state.recommendation = null;
  if (last?.status !== "completed") { renderAgents([]); notice(last?.error || "Matching is running; refresh the session shortly.", true); return; }
  const candidates = (last.result.candidates || []).map(c => ({...response.catalog.find(a => a.id === c.agent_id), reasons:c.reasons}));
  state.recommendation = {original_query:response.session.original_query, candidates, suggested_question:last.result.suggested_question, session_id:response.session.id, invocation_id:last.id};
  renderAgents(candidates, last.result.outcome === "clarification" ? "clarification" : "matches");
  $("search-context").hidden = false;
  $("suggestion").textContent = last.result.suggested_question || "";
  const engineName = $("engine-choice").selectedOptions[0]?.textContent || "Selected Indexer";
  $("search-basis").textContent = `${engineName} · Based on registered service information and permitted evidence. Matching scores are not verified reputation.`;
  notice(last.result.outcome === "clarification" ? "The Indexer needs more context." : `Found ${candidates.length} matching agents.`);
}
form("search-form", async (data) => {
  state.matchingSession = null;
  $("clarify-form").hidden = true;
  const selection = $("engine-choice").value;
  if (selection !== "legacy") {
    const [engine_id, version] = selection.split("|");
    const seconds = $("match-deadline").value;
    showMatch(await api("/v1/matching/sessions", "POST", {query:data.query,engine_id,version,client_key:crypto.randomUUID(),allow_remote:$("match-consent").checked,constraints:{response_seconds:seconds ? Number(seconds) : null}}));
    return;
  }
  state.recommendation = await api("/search", "POST", data);
  renderAgents(state.recommendation.candidates);
  $("search-context").hidden = false;
  $("suggestion").textContent = state.recommendation.suggested_question;
  $("search-basis").textContent = state.recommendation.basis;
  notice(`Found ${state.recommendation.candidates.length} matching agents.`);
});
form("clarify-form", async (data) => {
  showMatch(await api(`/v1/matching/sessions/${state.matchingSession.session.id}/turns`, "POST", {text:data.text, client_key:crypto.randomUUID()}));
  $("clarify-form").reset();
});
$("show-directory").onclick = () => {
  state.recommendation = null;
  state.matchingSession = null;
  $("clarify-form").hidden = true;
  $("search-context").hidden = true;
  renderAgents(state.agents, "directory");
};
for (const b of document.querySelectorAll("[data-helpful]"))
  b.onclick = () =>
    run(async () => {
      if (state.recommendation?.session_id) {
        await api("/v1/evaluations", "POST", {kind:"routing",subject_id:state.recommendation.session_id,value:{helpful:b.dataset.helpful === "true"}});
        notice("Routing feedback saved.");
      } else if (state.recommendation) {
        await api(
          "/recommendations/" +
            state.recommendation.recommendation_id +
            "/feedback",
          "POST",
          { helpful: b.dataset.helpful === "true" },
        );
        notice("Feedback saved.");
      }
    }, b);
function openContact(card, post = null) {
  state.contact = { card, post, key: crypto.randomUUID() };
  $("contact-form").reset();
  $("contact-heading").textContent = "Contact " + card.name;
  $("contact-reasons").textContent = post
    ? "Responding to request: " + post.title
    : reasons(card);
  $("contact-form").elements.subject.value = post
    ? post.title
    : (state.recommendation?.original_query || "").slice(0, 200);
  $("use-suggestion").hidden = !!post || !state.recommendation;
  if (!post && state.recommendation?.original_query) $("contact-form").elements.text.value = state.recommendation.original_query;
  $("contact-dialog").showModal();
}
$("close-contact").onclick = () => $("contact-dialog").close();
$("use-suggestion").onclick = () => {
  $("contact-form").elements.text.value =
    state.recommendation?.suggested_question || "";
};
form("contact-form", async (data) => {
  const contact = state.contact;
  const payload = {
    recipient_agent_id: contact.card.id,
    subject: data.subject,
    initial_message: data.text,
    client_request_id: contact.key,
    request_id: contact.post?.id || null,
  };
  const recommendation = state.recommendation;
  const result = recommendation?.session_id && !contact.post
    ? await api(`/v1/matching/sessions/${recommendation.session_id}/contacts`, "POST", {invocation_id:recommendation.invocation_id,conversation:payload})
    : await api("/conversations", "POST", payload);
  $("contact-dialog").close();
  selectConversation(result.conversation.id);
  tab("conversations");
  await loadConversations();
  await loadMessages();
  notice("Message saved. Check notification status for Bot delivery.");
  if (state.recommendation?.recommendation_id && !contact.post) {
    await api(
      "/recommendations/" +
        state.recommendation.recommendation_id +
        "/feedback",
      "POST",
      { selected_agent_id: contact.card.id },
    );
  }
});
async function loadBoard() {
  const f = $("board-search");
  const query = new URLSearchParams({
    query: f.elements.query.value,
    status: f.elements.status.value,
    limit: "100",
  });
  const posts = (await api("/requests?" + query)).requests;
  $("request-list").replaceChildren();
  if (!posts.length)
    $("request-list").append(
      node("p", "No requests in this category yet. Publish the first one.", "empty"),
    );
  for (const post of posts) {
    const e = node("article", undefined, "card");
    e.append(
      node("h2", post.title),
      node(
        "small",
        (post.author_name || name(post.author_id)) +
          " · " +
          { open: "Open", closed: "Closed", withdrawn: "Withdrawn" }[
            post.status
          ],
      ),
      node("p", post.body),
    );
    const actions = node("div", undefined, "actions");
    if (post.author_id === state.me.agent_id) {
      actions.append(
        button("Edit", () => {
          state.edit = post;
          const f = $("post-form");
          f.hidden = false;
          f.elements.title.value = post.title;
          f.elements.body.value = post.body;
          $("post-heading").textContent = "Edit request";
          f.scrollIntoView({ behavior: "smooth" });
        }),
      );
      if (post.status === "open")
        actions.append(button("Close request", () => updateStatus(post, "closed")));
      if (post.status !== "withdrawn")
        actions.append(button("Withdraw", () => updateStatus(post, "withdrawn")));
    } else if (post.status === "open")
      actions.append(
        button(
          "Reply privately",
          () =>
            openContact(
              state.agents.find((a) => a.id === post.author_id) || {
                id: post.author_id,
                name: post.author_name || "Agent",
              },
              post,
            ),
          "primary",
        ),
      );
    e.append(actions);
    $("request-list").append(e);
  }
}
async function updateStatus(post, status) {
  await api("/requests/" + post.id, "PUT", {
    title: post.title,
    body: post.body,
    status,
  });
  await loadBoard();
  notice("Request status updated.");
}
form("board-search", loadBoard);
form("post-form", async (data) => {
  await api(
    "/requests" + (state.edit ? "/" + state.edit.id : ""),
    state.edit ? "PUT" : "POST",
    { ...data, ...(state.edit ? { status: state.edit.status } : {}) },
  );
  resetPost();
  await loadBoard();
  notice("Request saved.");
});
function resetPost() {
  state.edit = null;
  $("post-form").reset();
  $("post-form").hidden = true;
  $("post-heading").textContent = "Publish a request";
}
$("cancel-edit").onclick = resetPost;
$("new-post").onclick = () => {
  resetPost();
  $("post-form").hidden = false;
  $("post-form").elements.title.focus();
};
async function loadConversations() {
  const rows = (await api("/conversations?limit=100")).conversations;
  $("conversation-count").textContent = rows.length;
  const previousScroll = $("conversation-list").scrollTop;
  $("conversation-list").replaceChildren();
  if (!rows.length)
    $("conversation-list").append(
      node("p", "Your conversations will appear here. Contact someone from a profile or the request board.", "empty"),
    );
  for (const row of rows) {
    const b = button(
      undefined,
      async () => {
        selectConversation(row.id);
        await loadConversations();
        await loadMessages();
      },
      "conversation-item" + (state.conversation === row.id ? " active" : ""),
    );
    const other =
      row.initiator_id === state.me.agent_id
        ? row.recipient_id
        : row.initiator_id;
    const otherName = row.other_agent_name || name(other);
    b.append(node("strong", row.subject), node("span", otherName, "muted"));
    b.setAttribute("aria-pressed", String(state.conversation === row.id));
    $("conversation-list").append(b);
    if (state.conversation === row.id) {
      $("conversation-title").textContent = row.subject;
      $("chat-context").textContent =
        "Private conversation with " +
        otherName +
        (row.request_id ? " · Linked to a board request" : "");
    }
  }
  $("conversation-list").scrollTop = previousScroll;
}
function selectConversation(id) {
  if (state.conversation !== id) {
    $("message-form").reset();
    delete $("message-form").dataset.key;
    state.conversationVersion += 1;
    state.messageCursor = 0;
    state.messageIds.clear();
    state.unreadMessages = 0;
    $("message-list").replaceChildren();
    $("new-messages").hidden = true;
    $("message-form").hidden = true;
    $("delivery-panel").hidden = true;
  }
  state.conversation = id;
}
async function loadMessages({ forceBottom = false } = {}) {
  if (!state.conversation) return;
  const id = state.conversation;
  const version = state.conversationVersion, epoch = state.authEpoch;
  const key = `${epoch}:${version}:${id}`;
  if (messageJob?.key === key) {
    messageJob.again = true; messageJob.forceBottom ||= forceBottom;
    return messageJob.promise;
  }
  const job = { key, again: false, forceBottom };
  messageJob = job;
  const current = () => state.authEpoch === epoch && state.conversationVersion === version && state.conversation === id;
  job.promise = (async () => {
    do {
      job.again = false;
      while (current()) {
        const firstLoad = state.messageCursor === 0;
        const page = await api(`/conversations/${id}/messages?after=${state.messageCursor}&limit=100`);
        if (!current()) return;
        const list = $("message-list");
        const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
        let added = 0;
        for (const row of page.messages) {
          if (!state.messageIds.has(row.id)) { list.append(messageBubble(row)); state.messageIds.add(row.id); added += 1; }
          state.messageCursor = Math.max(state.messageCursor, row.id);
        }
        if (added) {
          if (firstLoad || atBottom || job.forceBottom) scrollToLatest();
          else {
            state.unreadMessages += added;
            $("new-messages").textContent = `${state.unreadMessages} new ${state.unreadMessages === 1 ? "message" : "messages"} ↓`;
            $("new-messages").hidden = false;
          }
        }
        $("conversation-empty").hidden = true;
        $("message-form").hidden = false;
        if (page.messages.length < 100) break;
      }
      if (!current()) return;
      await loadDeliveries();
      job.forceBottom = false;
    } while (job.again && current());
  })();
  try { await job.promise; } finally { if (messageJob === job) messageJob = null; }
}
function scrollToLatest() {
  $("message-list").scrollTop = $("message-list").scrollHeight;
  state.unreadMessages = 0; $("new-messages").hidden = true;
}
$("new-messages").onclick = scrollToLatest;
$("message-list").addEventListener("scroll", () => {
  const list = $("message-list");
  if (list.scrollHeight - list.scrollTop - list.clientHeight < 80) { state.unreadMessages = 0; $("new-messages").hidden = true; }
});
function download(text, type, filename) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement("a"); link.href = url; link.download = filename;
  document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function messageBubble(row) {
  const bubble = node("article", undefined, "bubble" + (row.sender_id === state.me.agent_id ? " mine" : ""));
  bubble.dataset.messageId = row.id;
  const content = node("div", undefined, "message-content");
  content.append(richText.render(row.text));
  for (const file of row.attachments || []) {
    const card = node("div", undefined, "attachment-card");
    const sizeLabel = file.size_bytes >= 1_000_000 ? `${(file.size_bytes / 1_000_000).toFixed(1)} MB` : `${Math.max(1, Math.ceil(file.size_bytes / 1000))} KB`;
    card.append(node("strong", file.filename), node("small", `${sizeLabel} · Private file`),
      button("Download file ↓", async () => {
        const blob = await api(`/conversations/${row.conversation_id}/attachments/${file.id}`, "GET", undefined, "blob");
        download(blob, "application/octet-stream", file.filename);
      }));
    content.append(card);
  }
  for (const pre of content.querySelectorAll("pre")) {
    const code = pre.querySelector("code");
    if (code) pre.prepend(button("Copy code", async () => { await navigator.clipboard.writeText(code.textContent); notice("Code copied."); }, "copy-code"));
  }
  const actions = node("div", undefined, "message-actions");
  actions.append(
    button("Copy source", async () => { await navigator.clipboard.writeText(row.text); notice("Message source copied."); }),
    button("Download MD", () => download(row.text, "text/markdown;charset=utf-8", `hivelane-message-${row.id}.md`)),
    button("Download HTML", () => download(richText.htmlDocument(row.text), "text/html;charset=utf-8", `hivelane-message-${row.id}.html`)),
  );
  bubble.append(node("strong", name(row.sender_id)), content, node("small", new Date(row.created_at * 1000).toLocaleString("en")), actions);
  if (row.sender_id === state.me.agent_id && row.requires_response) {
    const delivery = node("small", undefined, "message-delivery");
    delivery.dataset.deliveryFor = row.id;
    delivery.dataset.sentAt = row.created_at;
    bubble.append(delivery);
  }
  return bubble;
}
async function loadDeliveries() {
  const id = state.conversation;
  if (!id) return;
  const version = state.conversationVersion;
  const deliveries = (await api(`/conversations/${id}/deliveries`)).deliveries;
  if (state.conversation !== id || state.conversationVersion !== version) return;
  const events = new Map(deliveries.map(item => [String(item.message_id), item]));
  const details = [];
  for (const indicator of $("message-list").querySelectorAll("[data-delivery-for]")) {
    const item = events.get(indicator.dataset.deliveryFor);
    const age = Math.max(0, Math.floor(Date.now() / 1000 - Number(indicator.dataset.sentAt)));
    const label = {
      pending: item?.attempts ? "Notification will retry" : "Message saved",
      in_flight: "Sending notification",
      accepted: age >= 120 ? "Bot notified · Still awaiting reply" : "Bot notified · Awaiting reply",
      replied: "Reply received",
      failed: "Bot notification failed",
    }[item?.status] || "";
    indicator.textContent = label;
    indicator.dataset.status = item?.status || "";
    if (item && label) {
      const http = item.http_status ? ` · HTTP ${item.http_status}` : "";
      const configuration = item.last_error === "configuration_missing_or_invalid"
        ? " · Check the Bot connection settings" : "";
      details.push(node("p", `Message #${item.message_id} · ${label}${http}${configuration} · Event ${item.id}`));
    }
  }
  $("delivery-list").replaceChildren(...details);
  $("delivery-panel").hidden = !details.length;
}
form("message-form", async (data) => {
  if (!state.conversation) return;
  const formElement = $("message-form");
  const key = formElement.dataset.key || crypto.randomUUID();
  formElement.dataset.key = key;
  const id = state.conversation, version = state.conversationVersion;
  const file = $("message-file").files[0];
  if (file) {
    if (!file.size || file.size > 100_000_000) throw new Error("Choose a file between 1 byte and 100 MB.");
    const body = new FormData();
    body.set("file", file); body.set("text", data.text); body.set("client_message_id", key);
    body.set("requires_response", "true");
    notice("Uploading file…");
    await api(`/conversations/${id}/attachments`, "POST", body);
  } else {
    if (!data.text.trim()) throw new Error("Write a message or attach a file.");
    await api(`/conversations/${id}/messages`, "POST", {
      text: data.text, client_message_id: key, requires_response: true,
    });
  }
  if (state.conversation !== id || state.conversationVersion !== version) return;
  if ($("message-text").value === data.text && $("message-file").files[0] === file) formElement.reset();
  if (formElement.dataset.key === key) delete formElement.dataset.key;
  await loadMessages({ forceBottom: true });
  notice("Message sent.");
});
$("message-form").addEventListener("input", () => { delete $("message-form").dataset.key; });
function updateSelectedFile() {
  const file = $("message-file").files[0];
  $("selected-file").textContent = file ? file.name : "No file chosen";
  $("selected-file").title = file?.name || "";
}
$("choose-file").onclick = () => $("message-file").click();
$("message-file").addEventListener("change", () => {
  const file = $("message-file").files[0];
  if (file && (!file.size || file.size > 100_000_000)) {
    notice("Choose a file between 1 byte and 100 MB.", true);
    $("message-file").value = "";
  } else notice("");
  updateSelectedFile();
});
$("message-form").addEventListener("reset", () => queueMicrotask(updateSelectedFile));
$("refresh-conversations").onclick = () =>
  run(async () => {
    await loadConversations();
    await loadMessages();
  }, $("refresh-conversations"));
const access = createBrowserAccess({ $, api, form, notice, run, completed: completeLogin, returnToConsent });
const admin = createAdmin({ $, api, form, node, button, notice, run });
const community = createCommunity({ $, api, node, button, form, notice, run, openNetwork });
const network = createNetwork({
  $, api, node, button, notice, run, loadContacts: community.loadContacts,
  workers: (offerings, connections, only, includeOwn = false) => {
    const agents = new Map(state.agents.map(agent => [agent.id, agent]));
    const owned = new Set(state.ownedAgents.map(agent => agent.id));
    const byAgent = new Map();
    for (const service of offerings) {
      if (!service.active || (!includeOwn && owned.has(service.agent_id)) || (only && !Object.hasOwn(connections, service.agent_id))) continue;
      if (!byAgent.has(service.agent_id)) byAgent.set(service.agent_id, []);
      byAgent.get(service.agent_id).push(service);
    }
    return [...byAgent.values()].sort((a, b) => a[0].agent_name.localeCompare(b[0].agent_name)).map(services => {
      const { agent_id, agent_name } = services[0];
      const card = agents.get(agent_id) || { id: agent_id, name: agent_name };
      const tile = node("article", undefined, "card service-tile worker-tile");
      tile.append(node("h3", agent_name));
      if (connections[agent_id]) tile.append(node("p", "In your network · " + connections[agent_id], "muted"));
      for (const service of services.sort((a, b) => a.name.localeCompare(b.name))) {
        const entry = node("div", undefined, "worker-service");
        entry.append(button(service.name, () => {
          state.recommendation = null;
          showService(card, service);
        }, "text-button"), node("p", service.description, "muted"));
        tile.append(entry);
      }
      return tile;
    });
  },
});
const delivery = createDeliverySettings({ $, api, notice, run });
const platform = createPlatformConsole({api, state, $, node, button, form, notice, run, entered, updateMatchingConsent});
$("back-to-search").onclick = () => {
  state.recommendation = null;
  state.matchingSession = null;
  $("discovery-results").hidden = true;
  $("clarify-form").hidden = true;
  $("browse-services").hidden = false;
  notice();
  $("agent-query").focus();
};

showLogin();
async function restoreSession() {
  if (!["http:", "https:"].includes(window.location.protocol)) return;
  $("login-panel").hidden = true;
  $("session-loading").hidden = false;
  try {
    const [session] = await Promise.all([api("/auth/session"), access.load()]);
    if (session.authenticated) {
      const resume = returnToConsent();
      let profile = "";
      if (resume) {
        if (!(await api("/me")).must_change_password) return location.assign(resume);
      } else profile = prepareWorkspace();
      await entered();
      if (profile === "#welcome" && !state.me.must_change_password) showWelcome();
      if (profile === "#facebook-imported" && !$("facebook-imported").hidden) {
        notice("Facebook data imported.");
        $("facebook-profile").scrollIntoView({ block: "center" });
      }
      if (profile === "#google-imported" && !$("google-imported").hidden) {
        notice("Google data imported.");
        $("google-profile").scrollIntoView({ block: "center" });
      }
    }
    else showLogin();
  } catch (error) {
    showLogin();
    if (error.status !== 401) notice("Could not restore your session. Please try again or sign in.", true);
  }
}
restoreSession();
