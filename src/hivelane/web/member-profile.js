export function memberPhoto(node, name, photoUrl) {
  const avatar = node("span", undefined, "member-avatar");
  avatar.setAttribute("aria-hidden", "true");
  avatar.append(node("span", Array.from(name.trim())[0]?.toUpperCase() || "•"));
  if (photoUrl) {
    const image = node("img");
    image.alt = "";
    image.referrerPolicy = "no-referrer";
    image.loading = "lazy";
    image.onerror = () => image.remove();
    image.src = photoUrl;
    avatar.append(image);
  }
  return avatar;
}

export function memberLink(node, person, note) {
  const link = node("a", undefined, "member-link");
  link.href = "#network/member/" + encodeURIComponent(person.username);
  const label = node("span");
  label.append(node("strong", person.display_name), node("span", note, "muted member-note"));
  link.append(memberPhoto(node, person.display_name, person.photo_url), label);
  return link;
}
