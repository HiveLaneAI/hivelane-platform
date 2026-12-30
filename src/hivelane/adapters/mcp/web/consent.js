"use strict";
const byId = id => document.getElementById(id);
const root = document.querySelector("main");
const grants = JSON.parse(root.dataset.grants);
const requesterMode = root.dataset.requesterMode;
const hasRoles = Object.keys(grants).length > 0;
const form = byId("consent-form");
const {agent_id: agent, new_agent_name: nameInput, purpose, manage_reply_notifications: replies,
  manage_worker_notifications: jobs} = form.elements;
const permissions = [...form.querySelectorAll("li[data-scope]")];
const status = byId("status");
let busy = false;

byId("roles").hidden = !hasRoles;
for (const radio of purpose) {
  radio.disabled = !grants[radio.value];
  radio.required = !radio.disabled;
  if (requesterMode) radio.parentElement.hidden = radio.disabled;
}
if (requesterMode) {
  byId("shared-agent").textContent =
    "Connections using this agent share its conversations. Create a new agent to keep them separate.";
  byId("roles").querySelector(".hint").textContent =
    "Find help lets this agent use your account credits. Each service request reserves 1 credit. " +
    "You pay only for a delivered result. Clarifying questions are free.";
  byId("optional-title").textContent = "Allow this app to subscribe to MCP Events (optional)";
  byId("optional").querySelector(".hint").textContent =
    "Basic checks work without notifications. Automatic replies require a compatible app and an active subscription.";
  if (!hasRoles) {
    byId("limited").hidden = false;
    byId("limited").textContent = "To find help, reconnect from your app and request discovery and messaging access.";
  }
} else if (!grants.both) {
  byId("limited").hidden = false;
  if (!hasRoles) {
    byId("limited").textContent = "To choose a role, reconnect from your app with messaging access plus discovery or service access.";
  } else {
    byId("limited").textContent = !grants.worker
      ? "To take on jobs, reconnect from your app and request messaging and service access. Include worker setup for MCP Events."
      : "To find help, reconnect from your app and request discovery and messaging access.";
  }
}

function optional(field, available) {
  field.parentElement.hidden = field.disabled = !available;
  if (!available) field.checked = false;
}

function update() {
  const creating = agent.value === "new";
  byId("create").hidden = nameInput.disabled = !creating;
  byId("shared-agent").hidden = !agent.value || creating;
  byId("agent-id").textContent = agent.value && !creating ? "Agent ID " + agent.value : "";

  const scopes = (hasRoles || requesterMode) ? grants[purpose.value] || [] : permissions.map(li => li.dataset.scope);
  optional(replies, requesterMode !== "basic" && purpose.value !== "worker" && scopes.includes("hivelane:messages"));
  optional(jobs, scopes.includes("hivelane:worker-setup"));
  byId("optional").hidden = replies.disabled && jobs.disabled;
  byId("web-services").hidden = !["worker", "both"].includes(purpose.value) || scopes.includes("hivelane:services");
  byId("both-directions").hidden = purpose.value !== "both";
  byId("permissions").hidden = !scopes.length;
  for (const li of permissions) {
    const scope = li.dataset.scope;
    li.hidden = !scopes.includes(scope) || (scope === "hivelane:worker-setup" && !jobs.checked);
  }
  const valid = agent.value && (!creating || nameInput.value.trim()) && permissions.some(li => !li.hidden);
  form.querySelector("button").disabled = busy || !valid;
  byId("deny").disabled = busy;
}

async function action(path, values) {
  if (busy) return;
  busy = true;
  update();
  status.textContent = "";
  try {
    const response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-Hivelane-Client": "browser"},
      body: JSON.stringify({request_id: root.dataset.requestId, csrf: root.dataset.csrf, ...values}),
    });
    const result = await response.json();
    if (path === "/api/auth/consent-session" && [401, 403].includes(response.status)) return;
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Check your input and try again.");
    if (result.redirect_url) {
      window.location.assign(result.redirect_url);
      return;
    }
    const counts = new Map();
    for (const {name} of result.agents) counts.set(name, (counts.get(name) || 0) + 1);
    for (const item of result.agents) {
      const duplicate = counts.get(item.name) > 1;
      agent.add(new Option(duplicate ? item.name + " · " + item.id.slice(0, 8) : item.name, item.id));
    }
    if (!result.agents.length) agent.value = "new";
    byId("account").textContent = "Signed in as " + result.username;
    byId("sign-in").hidden = true;
    form.hidden = false;
  } catch (error) {
    status.textContent = error.message || "The connection could not be completed.";
  } finally {
    busy = false;
    update();
  }
}

form.addEventListener("input", update);
form.addEventListener("submit", event => {
  event.preventDefault();
  if (form.querySelector("button").disabled) return;
  action("/oauth/approve", {
    allow: true,
    ...(agent.value === "new" ? {new_agent_name: nameInput.value.trim()} : {agent_id: agent.value}),
    ...(hasRoles ? {purpose: purpose.value} : {}),
    manage_reply_notifications: replies.checked,
    manage_worker_notifications: jobs.checked,
  });
});
byId("deny").addEventListener("click", () => action("/oauth/approve", {allow: false}));
action("/api/auth/consent-session");
