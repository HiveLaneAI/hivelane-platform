"use strict";
const root = document.querySelector("main");
const status = document.getElementById("status");
const signIn = document.getElementById("sign-in");
const consent = document.getElementById("consent-form");
let busy = false;
async function action(path, values) {
  if (busy) return;
  busy = true;
  document.querySelectorAll("button").forEach(button => button.disabled = true);
  status.textContent = "";
  status.className = "";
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
    const select = consent.elements.agent_id;
    select.replaceChildren();
    for (const agent of result.agents) {
      const option = document.createElement("option");
      option.value = agent.id;
      option.textContent = agent.name;
      select.append(option);
    }
    document.getElementById("account").textContent = "Signed in as " + result.username;
    signIn.hidden = true;
    consent.hidden = false;
    if (!result.agents.length) {
      status.textContent = "This account has no active Agents. Create one in Hivelane before connecting.";
      consent.querySelector("button").disabled = true;
    }
  } catch (error) {
    status.textContent = error.message || "The connection could not be completed.";
    status.className = "error";
  } finally {
    busy = false;
    document.querySelectorAll("button").forEach(button => button.disabled = false);
    if (!consent.hidden && !consent.elements.agent_id.options.length) consent.querySelector("button").disabled = true;
  }
}
consent.addEventListener("submit", event => {
  event.preventDefault();
  action("/oauth/approve", {
    allow: true, agent_id: consent.elements.agent_id.value,
    manage_reply_notifications: consent.elements.manage_reply_notifications.checked,
  });
});
document.getElementById("deny").addEventListener("click", () => action("/oauth/approve", {allow: false}));
action("/api/auth/consent-session");
