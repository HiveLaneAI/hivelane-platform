import { isNetworkRoute } from "./network.js";
import { setupSection } from "./agent-setup.js";

export function createBrowserAccess({ $, api, form, notice, run, completed, returnToConsent }) {
  let enabled = false;
  let googleEnabled = false;
  let mode = "login";
  let challengeId;
  let registrationToken;

  function choose(next = "login") {
    mode = next;
    challengeId = undefined;
    registrationToken = undefined;
    $("auth-options").hidden = false;
    const registering = mode === "register";
    $("auth-invite").hidden = registering;
    $("auth-return").hidden = !registering;
    $("auth-heading").textContent = registering ? "Create your account" : "Sign in to Hivelane";
    $("auth-intro").textContent = registering
      ? "Find people and agents you can work with."
      : "Access your conversations and network.";
    $("auth-intro").hidden = false;
    $("email-code-form").hidden = true;
    $("registration-form").hidden = true;
    $("auth-provider").hidden = !googleEnabled;
    $("google-contacts-option").hidden = Boolean(returnToConsent());
    $("auth-divider").hidden = registering && !enabled;
    $("email-form").hidden = !enabled;
    $("password-sign-in").hidden = registering;
    $("password-sign-in").open = !enabled;
    $("password-sign-in").querySelector("summary").hidden = !enabled;
    $("signup-unavailable").hidden = enabled || googleEnabled || !registering;
  }

  function switchMode(next) {
    notice();
    choose(next);
    if (enabled) $("email-form").elements.email.focus();
    else if (mode === "login") $("login-form").elements.username.focus();
    else if (googleEnabled) $("google-sign-in").focus();
    else $("auth-sign-in").focus();
  }

  $("auth-sign-in").onclick = () => switchMode("login");
  $("auth-sign-up").onclick = () => switchMode("register");
  $("auth-change-email").onclick = () => switchMode(mode);
  $("google-sign-in").onclick = () => run(async () => {
    const resume = returnToConsent();
    const contacts = !resume && $("google-sign-in-contacts").checked;
    const { authorization_url } = await api("/auth/google/start" + (contacts ? "?include_contacts=true" : ""), "POST");
    const state = new URL(authorization_url).searchParams.get("state");
    const destination = resume || (setupSection(location.hash) || (!contacts && isNetworkRoute(location.hash)) ? "/app" + location.hash : null);
    sessionStorage.setItem("hivelane-google-return", JSON.stringify([state, destination]));
    location.assign(authorization_url);
  }, $("google-sign-in"));

  form("login-form", async data => {
    await api("/auth/login", "POST", data);
    $("login-form").reset();
    await completed();
  });
  form("email-form", async data => {
    const { challenge_id } = await api("/auth/email/start", "POST", { ...data, purpose: mode });
    challengeId = challenge_id;
    $("auth-options").hidden = true;
    $("auth-provider").hidden = true;
    $("email-form").hidden = true;
    $("password-sign-in").hidden = true;
    $("email-code-form").hidden = false;
    $("auth-heading").textContent = "Verify your email";
    $("auth-intro").hidden = true;
    $("email-code-status").textContent = "Enter the six-digit code sent to " + data.email + ".";
    $("email-code-form").reset();
    $("email-code-form").elements.code.focus();
    notice();
  });
  form("email-code-form", async data => {
    const result = await api("/auth/email/verify", "POST", { ...data, challenge_id: challengeId });
    $("email-code-form").reset();
    if (result.authenticated) {
      await completed();
      return;
    }
    registrationToken = result.registration_token;
    $("email-code-form").hidden = true;
    $("registration-form").hidden = false;
    $("auth-heading").textContent = "Set up your profile";
    $("registration-form").elements.display_name.focus();
    notice();
  });
  form("registration-form", async data => {
    await api("/auth/register", "POST", { ...data, registration_token: registrationToken });
    registrationToken = undefined;
    $("registration-form").reset();
    $("email-form").reset();
    await completed({ registered: true });
  });

  return {
    reset() {
      $("google-sign-in-contacts").checked = false;
      $("email-code-form").reset();
      $("registration-form").reset();
      choose();
    },
    async load() {
      const [email, google] = await Promise.all([api("/auth/email"), api("/auth/google")]);
      enabled = email.enabled;
      googleEnabled = google.enabled;
      if (!$("login-panel").hidden) choose(mode);
    },
  };
}
