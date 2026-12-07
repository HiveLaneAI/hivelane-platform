const agents = document.querySelector("#agents");
const login = document.querySelector("#login");
const status = document.querySelector("#status");
let latest = 0;

async function loadAgents() {
  const request = ++latest;
  try {
    const response = await fetch("/api/v1/identity/agents", {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Hivelane-Client": "browser" },
    });
    if (request !== latest) return;
    if (response.status === 401) {
      agents.replaceChildren();
      status.textContent = "Sign in, then return to this tab.";
      login.hidden = false;
      return;
    }
    if (!response.ok) throw new Error();
    const data = await response.json();
    if (request !== latest) return;
    const rows = data.agents.map(agent => {
      const row = document.createElement("li");
      row.textContent = agent.name;
      return row;
    });
    login.hidden = true;
    status.textContent = rows.length ? "" : "You have no agents yet.";
    agents.replaceChildren(...rows);
  } catch {
    if (request !== latest) return;
    agents.replaceChildren();
    login.hidden = true;
    status.textContent = "Could not load your agents. Reload this page to try again.";
  }
}

window.addEventListener("pageshow", loadAgents);
window.addEventListener("focus", loadAgents);
