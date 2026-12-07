import { isNetworkRoute } from "./network.js";
import { setupSection } from "./agent-setup.js";

const params = new URLSearchParams(location.search);
const status = document.getElementById("google-callback-status");
history.replaceState(null, "", location.pathname);

async function complete() {
  const state = params.get("state"), code = params.get("code");
  const signin = state?.startsWith("sso_");
  const link = document.getElementById("google-callback-return");
  const [storedState, returnTo] = JSON.parse(sessionStorage.getItem("hivelane-google-return") || "[]");
  if (state && state === storedState) sessionStorage.removeItem("hivelane-google-return");
  const network = state && state === sessionStorage.getItem("hivelane-google-contacts-state");
  if (network) sessionStorage.removeItem("hivelane-google-contacts-state");
  if (signin) {
    document.querySelector("h1").textContent = "Google sign-in";
    status.textContent = "Finishing Google sign-in…";
    link.href = state === storedState ? "/sign-in" : "/app#profile-sources";
    link.textContent = "Return to Hivelane";
  } else if (network) {
    link.href = "/app#network";
    link.textContent = "Return to Network";
  }
  if (params.has("error") || !state || !code) {
    status.textContent = signin ? "Google sign-in was canceled." : "The Google import was canceled.";
    return;
  }
  try {
    const result = await fetch(signin ? "/api/auth/google/complete" : "/api/account/google/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Hivelane-Client": "browser" },
      credentials: "same-origin",
      body: JSON.stringify({ state, code }),
    });
    if (result.ok) {
      if (signin) {
        const { linked, contacts, registered } = await result.json();
        sessionStorage.removeItem("hivelane-google-import-outcome");
        if (contacts === "skipped" || contacts === "incomplete") sessionStorage.setItem("hivelane-google-import-outcome", contacts);
        const resume = state === storedState && typeof returnTo === "string" &&
          (/^\/oauth\/consent\?request=[A-Za-z0-9_-]{20,100}$/.test(returnTo) ||
            (returnTo.startsWith("/app#") && (isNetworkRoute(returnTo.slice(4)) || setupSection(returnTo.slice(4)))));
        const landing = registered && !contacts ? "/app#welcome" : "/app#network";
        location.replace(linked ? "/app#profile-sources" : resume ? returnTo : landing);
      } else location.replace(network ? "/app#network" : "/app#google-imported");
    } else if (!signin && result.status === 401) {
      status.textContent = "Sign in to Hivelane, then start the Google import again.";
    } else {
      const { detail } = await result.json();
      if (typeof detail !== "string") throw new Error();
      status.textContent = detail;
      if (signin && state === storedState && result.status === 409) {
        link.href = "/sign-in#profile-sources";
        link.textContent = "Sign in to your existing account";
      }
    }
  } catch {
    status.textContent = "Google could not complete this request. Return to Hivelane and try again.";
  }
}
complete();
