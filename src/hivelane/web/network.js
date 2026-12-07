import { memberLink, memberPhoto } from "./member-profile.js";

const routes = ["#network", "#network/friends", "#network/friends-of-friends", "#network/workers"];

const memberRoute = /^#network\/member\/([a-z0-9][a-z0-9_.-]{2,63})$/;

export function isNetworkRoute(hash) {
  return routes.includes(hash) || memberRoute.test(hash);
}

export function createNetwork({ $, api, node, button, notice, run, loadContacts, workers }) {
  const container = $("tab-network");
  let version = 0;
  let offerings = [];
  let providers = {};

  function addFriend(person) {
    return button("Add friend", async () => {
      await api("/account/contacts", "POST", { target: "@" + person.username });
      await load();
      notice("Friend request sent. View it in My friends & requests.");
    });
  }

  function suggest(person, note) {
    const row = node("div", undefined, "settings-item network-person");
    row.append(memberLink(node, person, note), addFriend(person));
    return row;
  }

  function contactDetails(person) {
    const sources = person.sources || [];
    return {
      source: sources.map(item => item.label).join(", ") || "Hivelane",
      email: [...new Set(sources.map(item => item.email).filter(Boolean))].join(", ") || "Not available",
    };
  }

  function previewRow(person) {
    const row = node("tr");
    const identity = node("th");
    identity.scope = "row";
    identity.append(memberLink(node, person, "@" + person.username));
    const { source, email } = contactDetails(person);
    const action = node("td");
    action.append(addFriend(person));
    row.append(identity, node("td", person.bio || "No introduction yet.", person.bio ? "" : "muted"),
      node("td", source), node("td", email), action);
    return row;
  }

  function renderWorkers() {
    const list = $("network-workers");
    const only = $("network-only-workers").checked;
    const cards = workers(offerings, providers, only);
    list.replaceChildren(...cards);
    if (!cards.length) list.append(node("p", only
      ? "No one in your visible network has a listed Worker yet. Turn off the filter to browse all Workers."
      : "No Workers have published a service yet.", "muted"));
  }

  function renderGoogle(google) {
    const imported = google.imported;
    const matches = imported?.members || [];
    $("network-google").hidden = !google.enabled;
    $("network-import").textContent = google.sync_active ? "Manage contact sync" : "Connect Google Contacts";
    $("network-import").dataset.connected = google.sync_active ? "yes" : "no";
    $("network-google-visible").checked = google.discoverable;
    $("network-google-visible").disabled = !google.has_verified_email;

    let status = "Connect Google Contacts to find people you know. Your contacts refresh when you use the website or a connected agent, at most once every 24 hours.";
    if (!google.enabled) status = "Google Contacts is unavailable on this server.";
    else if (imported?.needs_contact_reimport) status = "Sync Google Contacts to check for matches.";
    else if (imported?.contacts_included) {
      status = matches.length
        ? "People from your Google Contacts who allow others to find them."
        : "No new suggestions. Matches appear when a saved contact joins Hivelane and allows discovery.";
      if (imported.has_more_contacts) status += " Only part of your address book was checked.";
    }
    if (imported?.contacts_included && !google.sync_active) status += " Connect Google Contacts to enable automatic updates.";
    $("network-google-status").textContent = google.sync_pending ? "Updating your suggested friends…" : status;
    $("network-google-matches").replaceChildren(...matches.map(previewRow));
    $("suggested-friends-table").hidden = !matches.length;
    const outcome = sessionStorage.getItem("hivelane-google-import-outcome");
    if (outcome) {
      sessionStorage.removeItem("hivelane-google-import-outcome");
      const message = outcome === "skipped" ? "Signed in. You can grant Google Contacts access here any time."
        : "Signed in. Google Contacts could not finish syncing. Try again below.";
      $("network-import-outcome").textContent = message;
      $("network-import-outcome").hidden = false;
    }
  }

  async function loadMember(username, current) {
    const panel = $("network-member");
    panel.replaceChildren(node("p", "Loading member profile…", "muted"));
    let person;
    try {
      person = await api("/account/network/members/" + encodeURIComponent(username));
    } catch (error) {
      if (current === version) panel.replaceChildren(node("p", error.message, "muted"));
      return;
    }
    if (current !== version) return;
    const heading = node("header", undefined, "member-heading");
    const identity = node("div");
    identity.append(node("h2", person.display_name), node("p", "@" + person.username, "muted"));
    heading.append(memberPhoto(node, person.display_name, person.photo_url), identity);
    const details = node("dl", undefined, "member-contact-details");
    const { source, email } = contactDetails(person);
    details.append(node("dt", "Network source"), node("dd", source), node("dt", "Email"), node("dd", email));
    const about = node("section");
    about.append(node("h3", "About"), node("p", person.bio || "No introduction yet.", person.bio ? "" : "muted"));
    const directory = node("section");
    directory.append(node("h3", "Workers"));
    const grid = node("div", undefined, "grid");
    grid.replaceChildren(...workers(person.services, {}, false, true));
    directory.append(grid.childElementCount ? grid : node("p", "No published Workers yet.", "muted"));
    panel.replaceChildren(heading, details, about, directory);
  }

  async function load() {
    const hash = isNetworkRoute(location.hash) ? location.hash : "#network";
    const username = memberRoute.exec(hash)?.[1];
    const current = ++version;
    for (const panel of container.querySelectorAll("[data-network-page]")) {
      panel.hidden = panel.dataset.networkPage !== (username ? "member" : hash);
    }
    for (const link of container.querySelectorAll(".network-nav a")) {
      if (link.hash === hash) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    container.setAttribute("aria-busy", "true");
    try {
      if (username) await loadMember(username, current);
      else if (hash === "#network/friends") await loadContacts();
      else if (hash === "#network") {
        const google = await api("/account/google?include_connected=false&preview=true");
        if (current === version) {
          renderGoogle(google);
          if (google.sync_pending) setTimeout(() => {
            if (current === version && !document.hidden && !container.hidden) run(load);
          }, 3500);
        }
      } else if (hash === "#network/friends-of-friends") {
        const network = await api("/account/network");
        if (current !== version) return;
        $("network-visibility").checked = network.visible;
        const people = network.suggestions.map(person => suggest(person, "Mutual friends · " + person.via.join(", ")));
        $("network-suggestions").replaceChildren(...(people.length ? people : [
          node("p", "When a friend and one of their friends allow discovery, you’ll see them here along with your mutual connection.", "muted"),
        ]));
      } else {
        const [network, catalog] = await Promise.all([api("/account/network"), api("/v1/services")]);
        if (current !== version) return;
        providers = network.workers;
        offerings = catalog.services;
        renderWorkers();
      }
    } finally {
      if (current === version) container.removeAttribute("aria-busy");
    }
  }

  $("network-import").onclick = () => run(async () => {
    if ($("network-import").dataset.connected === "yes") {
      location.hash = "#profile-sources";
      return;
    }
    const { authorization_url } = await api("/account/google/start", "POST", { include_contacts: true });
    sessionStorage.setItem("hivelane-google-contacts-state", new URL(authorization_url).searchParams.get("state"));
    location.assign(authorization_url);
  }, $("network-import"));
  $("network-only-workers").onchange = renderWorkers;

  for (const [id, path, key] of [
    ["network-visibility", "/account/network/visibility", "visible"],
    ["network-google-visible", "/account/contacts/discoverability", "discoverable"],
  ]) {
    const control = $(id);
    control.onchange = () => run(async () => {
      try {
        await api(path, "PUT", { [key]: control.checked });
      } catch (error) {
        control.checked = !control.checked;
        throw error;
      }
      await load();
    }, control);
  }
  return {
    load,
    clear() {
      version += 1;
      offerings = [];
      providers = {};
      $("network-google").hidden = true;
      $("suggested-friends-table").hidden = true;
      $("network-import-outcome").hidden = true;
      $("network-only-workers").checked = false;
      for (const id of ["network-google-status", "network-google-matches", "network-suggestions", "network-workers", "network-member"]) $(id).replaceChildren();
    },
  };
}
