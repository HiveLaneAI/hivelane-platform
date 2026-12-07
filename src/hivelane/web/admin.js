export function createAdmin({ $, api, node, button, form, run, notice }) {
  let next = 0;

  async function findDelivery(id) {
    const result = $("delivery-result");
    result.hidden = true;
    const data = await api("/admin/deliveries" + (id ? "?event_id=" + encodeURIComponent(id) : ""));
    result.replaceChildren(
      node("h3", data.recipient),
      node("p", data.id, "muted"),
      node("p", `${data.status.replaceAll("_", " ")} · ${data.attempts} webhook attempts`),
    );
    if (data.http_status) result.append(node("span", `HTTP ${data.http_status}`, "status-badge"));
    if (data.last_error) result.append(node("p", data.last_error.replaceAll("_", " "), "muted"));
    result.hidden = false;
  }

  async function loadAccounts() {
    const data = await api("/admin/accounts?offset=" + next);
    const list = $("pilot-accounts");
    if (next === 0) list.replaceChildren();
    for (const account of data.accounts) {
      const item = node("div", undefined, "settings-item");
      item.append(node("strong", account.display_name),
        node("p", `@${account.username} · ${account.agents} active Agents`, "muted"));
      list.append(item);
    }
    if (!list.childElementCount) list.append(node("p", "There are no pilot accounts.", "muted"));
    next = data.next_offset;
    $("more-accounts").hidden = next === null;
  }

  async function loadHosts() {
    const { allowed_hosts } = await api("/admin/indexers");
    const list = $("allowed-indexers");
    list.replaceChildren();
    for (const host of allowed_hosts) {
      const item = node("div", undefined, "settings-item");
      item.append(node("p", host), button("Remove", async () => {
        await api("/admin/indexers/" + encodeURIComponent(host), "DELETE");
        await loadHosts();
        notice("Hostname removed.");
      }));
      list.append(item);
    }
    if (!list.childElementCount) list.append(node("p", "No external hosts approved.", "muted"));
  }

  async function open(section) {
    notice();
    for (const button of document.querySelectorAll("[data-admin]")) {
      if (button.dataset.admin === section) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
      $("admin-" + button.dataset.admin).hidden = button.dataset.admin !== section;
    }
    if (section === "indexers") await loadHosts();
    if (section === "accounts") {
      next = 0;
      await loadAccounts();
    }
  }

  for (const button of document.querySelectorAll("[data-admin]")) {
    button.onclick = () => run(() => open(button.dataset.admin), button);
  }
  form("delivery-lookup", data => findDelivery(data.event_id.trim()));
  form("allow-indexer", async data => {
    await api("/admin/indexers", "POST", data);
    $("allow-indexer").reset();
    await loadHosts();
    notice("Hostname approved.");
  });
  form("provision-account", async data => {
    const result = await api("/admin/accounts", "POST", data);
    $("provision-account").reset();
    $("pilot-initial-password").value = result.initial_password;
    $("pilot-credentials").hidden = false;
    next = 0;
    await loadAccounts();
    notice("Pilot account created.");
  });
  $("last-failed").onclick = () => run(() => findDelivery(), $("last-failed"));
  $("more-accounts").onclick = () => run(loadAccounts, $("more-accounts"));
  function clearPassword() {
    $("pilot-initial-password").value = "";
    $("pilot-credentials").hidden = true;
  }
  $("clear-pilot-credentials").onclick = clearPassword;

  function clear() {
    $("delivery-result").hidden = true;
    clearPassword();
    for (const id of ["delivery-result", "pilot-accounts", "allowed-indexers"]) $(id).replaceChildren();
    for (const id of ["delivery-lookup", "allow-indexer", "provision-account"]) $(id).reset();
  }

  return { open, clear };
}
