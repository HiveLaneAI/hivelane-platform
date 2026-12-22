"""Parse invite text without resolving links or reading account relationships."""

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_ROUTE = "/app#network/invite/"
_INVALID = "Enter a 12-character invite code or a complete invite link from this site."


def format_code(raw: str) -> str:
    """Group a 12-character identifier for copying and display."""
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def normalize_code(value: str, origin: str | None) -> str:
    """Accept plain codes or this instance's exact link prefix. Never follow a URL."""
    if not isinstance(value, str) or len(value) > 512 or not value.isascii():
        raise DomainError(422, _INVALID)
    text = value.strip(" ")
    if origin:
        text = text.removeprefix(origin + _ROUTE)
    raw = text.replace(" ", "").replace("-", "").upper()
    if len(raw) != 12 or any(char not in ALPHABET for char in raw):
        raise DomainError(422, _INVALID)
    return format_code(raw)


def handoff(value: str, origin: str | None) -> dict[str, str]:
    """Return the same web handoff for every well-formed code, even if it has expired."""
    code = normalize_code(value, origin)
    return {
        "status": "confirm_on_web",
        "confirmation_url": f"{origin or ''}{_ROUTE}{code}",
        "next_step": (
            "Give the owner this private link to review the invitation and confirm both "
            "accounts in Hivelane. Only the owner can send or accept a friend request. "
            "The invitation has not been verified and no request was sent. "
            "If the link fails, use Enter invite code in My network."
        ),
    }


def limit_preview(database, account_id: str, peer: str) -> None:
    """Charge every preview attempt to shared Web and hosted MCP counters."""
    rate_limit(database, "invite-preview:account:" + account_id, 60, 300)
    rate_limit(database, "invite-preview:peer:" + peer, 300, 300)
