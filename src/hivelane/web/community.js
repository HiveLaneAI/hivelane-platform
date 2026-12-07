import { memberLink, memberPhoto } from "./member-profile.js";

export function createCommunity({ $, api, node, button, form, notice, run, openNetwork }) {
  const facebookFields = $("facebook-import-form").elements;
  const friendSearch = $("facebook-friend-search");
  let facebookFriends = [];
  let shown = 25;
  const googleForm = $("google-import-form");
  const googleSubmit = googleForm.querySelector("button");
  const googleContacts = googleForm.elements.contacts;
  const discoverable = $("contact-discoverable");
  const googleMatches = $("google-match-list");
  let googleVersion = 0;
  let googleMembers = [];
  let googleShown = 25;

  function person(row) {
    return memberLink(node, row, "@" + row.username);
  }
  function item(details, ...actions) {
    const row = node("div", undefined, "settings-item");
    const controls = node("div", undefined, "actions");
    controls.append(...actions);
    row.append(details, controls);
    return row;
  }
  async function loadContacts() {
    const { received, sent, contacts } = await api("/account/contacts");
    const list = $("contacts-list");
    list.replaceChildren();
    const remove = (row, label) => button(label, async () => {
      await api("/account/contacts/" + row.id, "DELETE");
      await openNetwork();
    }, "text-button");
    if (received.length) {
      list.append(node("h4", "Received requests"));
      for (const row of received) {
        list.append(item(person(row), button("Accept", async () => {
          await api("/account/contacts/" + row.id + "/accept", "POST");
          await openNetwork();
          notice("Friend request accepted.");
        }), remove(row, "Decline")));
      }
    }
    if (sent.length) {
      list.append(node("h4", "Sent requests"));
      for (const row of sent) list.append(item(
        node("strong", row.target), node("span", "Pending", "status-badge"), remove(row, "Cancel request"),
      ));
    }
    list.append(node("h4", "Contacts"));
    if (!contacts.length) list.append(node("p", "Accepted requests appear here.", "muted"));
    for (const row of contacts) {
      const setting = node("label", undefined, "checkbox-label");
      const check = node("input");
      check.type = "checkbox";
      check.checked = row.use_for_matching;
      check.onchange = () => run(async () => {
        try {
          await api("/account/contacts/" + row.id, "PUT", { use_for_matching: check.checked });
        } catch (error) {
          check.checked = !check.checked;
          throw error;
        }
      }, check);
      setting.append(check, document.createTextNode("Use for matching"));
      setting.title = "Allow Hivelane Reference to use this contact for matching.";
      list.append(item(person(row), setting, remove(row, "Remove")));
    }
  }
  let photoAction;
  function previewPhoto(name, url) {
    $("member-photo-preview").replaceChildren(memberPhoto(node, name, url));
    $("member-remove-photo").hidden = !url;
  }
  $("member-remove-photo").onclick = () => {
    photoAction = "remove";
    previewPhoto($("account-profile-form").elements.display_name.value, null);
    notice("Choose Save profile to remove your photo.");
  };

  async function loadProfile() {
    const profile = await api("/account/profile");
    const fields = $("account-profile-form").elements;
    fields.display_name.value = profile.display_name;
    fields.bio.value = profile.bio;
    photoAction = undefined;
    previewPhoto(profile.display_name, profile.photo_url);
    $("identity").textContent = profile.display_name;
    $("contact-user-id").textContent = "@" + profile.username;
    $("profile-link-list").replaceChildren(...profile.links.map(link => {
      const anchor = node("a", link.title);
      anchor.href = link.url;
      anchor.target = "_blank";
      anchor.rel = "noopener noreferrer";
      return item(anchor, button("Remove", async () => {
        await api("/account/links/" + link.id, "DELETE");
        await loadProfile();
      }, "text-button"));
    }));
    return profile;
  }

  function renderFacebookFriends() {
    const query = friendSearch.value.trim().toLowerCase();
    const matches = facebookFriends.filter(name => name.toLowerCase().includes(query));
    const list = $("facebook-friend-list");
    list.replaceChildren(...matches.slice(0, shown).map(name => node("li", name)));
    if (!matches.length) {
      list.append(node("li", query ? "No matching friends." : "No friends have authorized this app yet.", "muted"));
    }
    $("facebook-more-friends").hidden = matches.length <= shown;
  }

  function clearFacebook() {
    facebookFriends = [];
    shown = 25;
    friendSearch.value = "";
    facebookFields.friends.checked = false;
    facebookFields.friends.disabled = true;
    $("facebook-import-form").querySelector("button").disabled = true;
    $("facebook-imported-profile").replaceChildren();
    $("facebook-friend-list").replaceChildren();
    $("facebook-imported-friends").open = false;
    $("facebook-imported").hidden = true;
    $("facebook-status").textContent = "";
  }

  async function loadFacebook() {
    const { enabled, imported } = await api("/account/facebook");
    clearFacebook();
    facebookFields.friends.disabled = !enabled;
    const submit = $("facebook-import-form").querySelector("button");
    submit.disabled = !enabled;
    submit.textContent = imported ? "Import again" : "Import from Facebook";
    $("facebook-status").textContent = imported
      ? "Private import"
      : enabled ? "Ready to import" : "Unavailable on this server";
    if (!imported) return;

    // Reuse the same selection on the next import unless the owner changes it.
    facebookFields.friends.checked = imported.friends_included;
    const profile = $("facebook-imported-profile");
    profile.append(node("p", new Date(imported.imported_at * 1000).toLocaleDateString(), "muted"));
    profile.append(node("p", imported.display_name));
    const actions = node("div", undefined, "actions");
    actions.append(button("Use this name", () => {
      const fields = $("account-profile-form").elements;
      fields.display_name.value = imported.display_name;
      fields.display_name.focus();
      notice("Review the name, then choose Save profile.");
    }));
    actions.append(button("Remove imported data", async () => {
      await api("/account/facebook", "DELETE");
      await loadFacebook();
      notice("Imported Facebook data removed.");
    }, "text-button"));
    profile.append(actions);
    facebookFriends = imported.friends;
    $("facebook-imported-friends").hidden = !imported.friends_included;
    const count = facebookFriends.length;
    $("facebook-friend-count").textContent =
      `Facebook friends (${count}${imported.has_more_friends ? " · partial import" : ""})`;
    renderFacebookFriends();
    $("facebook-imported").hidden = false;
  }

  friendSearch.oninput = () => {
    shown = 25;
    renderFacebookFriends();
  };
  $("facebook-more-friends").onclick = () => {
    shown += 25;
    renderFacebookFriends();
  };
  form("facebook-import-form", async data => {
    const result = await api("/account/facebook/start", "POST", { include_friends: data.friends === "on" });
    location.assign(result.authorization_url);
  });

  function clearGoogle() {
    googleVersion += 1;
    googleMembers = [];
    googleShown = 25;
    googleContacts.checked = false;
    googleContacts.disabled = true;
    googleSubmit.disabled = true;
    googleSubmit.textContent = "Import from Google";
    discoverable.checked = false;
    discoverable.disabled = true;
    $("google-status").textContent = "";
    $("contact-discovery-note").textContent = "";
    $("google-imported").hidden = true;
    $("google-imported-profile").replaceChildren();
    googleMatches.replaceChildren();
  }

  function showGoogleMatches() {
    googleMatches.replaceChildren(...googleMembers.slice(0, googleShown).map(member => item(
      person(member),
      button("Use User ID", async () => {
        await openNetwork();
        const target = $("friend-request-form").elements.target;
        target.value = "@" + member.username;
        target.focus();
      }, "text-button"),
    )));
    $("google-more-matches").hidden = googleShown >= googleMembers.length;
  }

  async function loadGoogle() {
    const version = ++googleVersion;
    const { enabled, imported, sync_active, has_verified_email, google_discovery_email, discoverable: optedIn } =
      await api("/account/google");
    if (version !== googleVersion) return;
    clearGoogle();
    googleContacts.disabled = !enabled;
    googleSubmit.disabled = !enabled;
    googleSubmit.textContent = imported ? "Import again from Google" : "Import from Google";
    $("google-status").textContent = !enabled ? "Unavailable on this server" : imported ? "Private import" : "Ready to import";
    discoverable.disabled = !has_verified_email;
    discoverable.checked = optedIn;
    const discoveryNote = $("contact-discovery-note");
    if (google_discovery_email) {
      discoveryNote.textContent = `Google verified ${google_discovery_email}. People who find you can see your profile and the email they already have in Google Contacts.`;
    } else {
      discoveryNote.textContent = has_verified_email
        ? "People who find you can see your profile and the email they already have in Google Contacts."
        : "Import Google Contacts and allow Google to share your Gmail address to turn this on.";
    }
    if (!imported) return;

    googleContacts.checked = !!sync_active;
    const profile = $("google-imported-profile");
    if (imported.contacts_included) {
      profile.append(node("p", sync_active
        ? "Automatic Contacts sync is on."
        : "To enable automatic updates, select Sync Google Contacts and connect again."));
      profile.append(button("Turn off sync and delete contacts", async () => {
        await api("/account/google/contacts", "DELETE");
        await loadGoogle();
        notice("Contacts removed. Automatic sync is off.");
      }, "text-button"));
    }
    profile.append(node("p", "Last imported " + new Date(imported.imported_at * 1000).toLocaleDateString(), "muted"));
    if (imported.photo_url) profile.append(memberPhoto(node, imported.display_name || "Google", imported.photo_url));
    if (imported.display_name) profile.append(node("strong", imported.display_name));
    if (imported.bio) profile.append(node("p", imported.bio));
    const actions = node("div", undefined, "actions");
    if (imported.display_name || imported.bio || imported.photo_url) {
      actions.append(button("Use profile details", () => {
        const fields = $("account-profile-form").elements;
        if (imported.display_name) fields.display_name.value = imported.display_name;
        if (imported.bio) fields.bio.value = imported.bio;
        if (imported.photo_url) {
          photoAction = "use_google";
          previewPhoto(fields.display_name.value, imported.photo_url);
        }
        fields.display_name.focus();
        notice("Review the imported details, then choose Save profile.");
      }));
    }
    actions.append(button("Remove imported data", async () => {
      await api("/account/google", "DELETE");
      await loadGoogle();
      notice("Imported Google data removed.");
    }, "text-button"));
    profile.append(actions);
    googleMembers = imported.members;
    $("google-matches").hidden = !enabled || !imported.contacts_included;
    $("google-matches-status").textContent = imported.needs_contact_reimport
      ? "Import Google Contacts again to find people on Hivelane."
      : (googleMembers.length
        ? `${googleMembers.length} ${googleMembers.length === 1 ? "match" : "matches"}`
        : "No matching Hivelane members yet.")
        + (imported.has_more_contacts ? " Only part of your address book was checked." : "");
    showGoogleMatches();
    $("google-imported").hidden = false;
  }

  async function loadGoogleLink() {
    const { enabled, linked } = await api("/auth/google/link");
    $("google-account-link").hidden = !enabled;
    $("google-link").hidden = linked;
    $("google-link-status").textContent = linked ? "Google sign-in linked" : "";
  }

  $("google-link").onclick = () => run(async () => {
    const { authorization_url } = await api("/auth/google/link", "POST");
    location.assign(authorization_url);
  }, $("google-link"));

  discoverable.onchange = () => run(async () => {
    const checked = discoverable.checked;
    const version = googleVersion;
    discoverable.disabled = true;
    try {
      await api("/account/contacts/discoverability", "PUT", { discoverable: checked });
    } catch (error) {
      if (version === googleVersion) discoverable.checked = !checked;
      throw error;
    } finally {
      if (version === googleVersion) discoverable.disabled = false;
    }
  });
  $("google-refresh-matches").onclick = () => run(loadGoogle, $("google-refresh-matches"));
  $("google-more-matches").onclick = () => {
    googleShown += 25;
    showGoogleMatches();
  };
  form("google-import-form", async data => {
    const result = await api("/account/google/start", "POST", { include_contacts: data.contacts === "on" });
    location.assign(result.authorization_url);
  });

  form("account-profile-form", async data => {
    await api("/account/profile", "PUT", { ...data, photo_action: photoAction });
    await loadProfile();
    notice("Profile saved.");
  });
  form("profile-link-form", async data => {
    await api("/account/links", "POST", data);
    $("profile-link-form").reset();
    await loadProfile();
  });
  form("friend-request-form", async data => {
    await api("/account/contacts", "POST", data);
    $("friend-request-form").reset();
    await openNetwork();
    notice("Request saved. A matching account can accept it.");
  });

  return { loadProfile, loadContacts, loadFacebook, clearFacebook, loadGoogle, loadGoogleLink, clearGoogle };
}
