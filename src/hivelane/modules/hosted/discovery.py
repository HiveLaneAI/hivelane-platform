"""Resolve shared Skill references against the current viewer's directory."""

import re

from hivelane.errors import DomainError

_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _linked_id(link, origin):
    # Match only routes emitted by this instance. Never resolve a hostname, follow a
    # link or turn an invalid exact reference into an unrestricted directory search.
    if origin:
        for route in ("/#service/hosted-", "/app#service/hosted-"):
            prefix = origin + route
            if link.startswith(prefix) and _ID.fullmatch(link[len(prefix) :]):
                return link[len(prefix) :]
    raise DomainError(422, "Use a complete hosted Skill link from this site.")


def _matches(row, term):
    # Use the same fields as the Reference Web directory, including its two tags.
    profile = row["specialist"]
    price = row["price"]
    fields = (
        row["title"],
        row["offer"],
        row["author"],
        profile["model"],
        profile["harness"],
        "Hosted skill",
        f"{price} credit{'s' if price != 1 else ''} per delivery",
    )
    return any(term in text.lower() for text in fields)


def search(hosted, viewer, *, query=None, service_link=None, service_id=None):
    if sum(arg is not None for arg in (query, service_link, service_id)) > 1:
        raise DomainError(422, "Choose one of query, service_link or service_id.")
    if service_link is not None:
        origin = hosted.settings.site_origin or hosted.settings.mcp_public_url
        service_id = _linked_id(service_link, origin)
    elif service_id is not None:
        service_id = service_id.removeprefix("hosted-")
        if not _ID.fullmatch(service_id):
            raise DomainError(422, "Use the hosted Skill ID from the listing.")

    result = hosted.directory(viewer, identifier=service_id)
    if service_id and not result["services"]:
        raise DomainError(404, "Published service not found")
    if query:
        term = query.strip().lower()
        return {"services": [row for row in result["services"] if _matches(row, term)]}
    return result
