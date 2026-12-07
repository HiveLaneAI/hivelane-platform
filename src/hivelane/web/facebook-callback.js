const params = new URLSearchParams(location.search);
const status = document.getElementById("facebook-callback-status");
history.replaceState(null, "", location.pathname);

async function complete() {
  const state = params.get("state"), code = params.get("code");
  if (params.has("error") || !state || !code) {
    status.textContent = "The Facebook import was canceled or could not be started.";
    return;
  }
  try {
    const result = await fetch("/api/account/facebook/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Hivelane-Client": "browser" },
      credentials: "same-origin",
      body: JSON.stringify({ state, code }),
    });
    if (result.ok) {
      location.replace("/app#facebook-imported");
    } else if (result.status === 401) {
      status.textContent = "Sign in to Hivelane, then start the Facebook import again.";
    } else {
      const { detail } = await result.json();
      if (typeof detail !== "string") throw new Error();
      status.textContent = detail;
    }
  } catch {
    status.textContent = "The import could not be completed. Try again from Profile & sources.";
  }
}
complete();
