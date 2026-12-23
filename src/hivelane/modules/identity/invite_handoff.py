"""Prepare a private web handoff without querying any account relationships."""

import base64
import hmac
import re
import time

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.security import token_digest

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_ROUTE = "/app#network/invite/"
_INVALID = "Enter a 12-character invite code or a complete invite link from this site."


def format_code(raw: str) -> str:
    """Group a 12-character identifier for copying and display."""
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def parse_invitation(value: str, origin: str | None) -> tuple[str, str | None]:
    """Accept plain codes or this instance's exact link prefix. Never follow a URL."""
    if not isinstance(value, str) or len(value) > 512 or not value.isascii():
        raise DomainError(422, _INVALID)
    text = value.strip(" ")
    reference = None
    if origin and text.startswith(origin + _ROUTE):
        text = text.removeprefix(origin + _ROUTE)
        if "." in text:
            text, reference = text.split(".", 1)
            if not re.fullmatch(r"[A-Za-z0-9_-]{22}", reference):
                raise DomainError(422, _INVALID)
    raw = text.replace(" ", "").replace("-", "").upper()
    if len(raw) != 12 or any(char not in ALPHABET for char in raw):
        raise DomainError(422, _INVALID)
    code = format_code(raw)
    if reference and text != code:
        raise DomainError(422, _INVALID)
    return code, reference


def normalize_code(value: str, origin: str | None) -> str:
    return parse_invitation(value, origin)[0]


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


def lookup_invitation(c, code, now):
    """Use the same issuer and invitation eligibility rules on both transports."""
    return c.execute(
        """SELECT i.id,i.owner,i.remaining,a.username FROM friend_invites i
                JOIN accounts a ON a.id=i.owner WHERE i.code_hash=? AND i.revoked_at IS NULL
                AND i.expires_at>? AND a.username NOT LIKE '~%'
                AND a.must_change_password=0""",
        (token_digest(code), now),
    ).fetchone()


def agent_reference(invite_id: str) -> str:
    """Bind an agent share to the owner's private, random invitation ID."""
    proof = hmac.digest(invite_id.encode(), b"hivelane:friend-invite:agent:v1", "sha256")
    return base64.urlsafe_b64encode(proof[:16]).decode("ascii").rstrip("=")


def agent_handoff(database, origin, value, viewer_username) -> dict[str, str]:
    """A plain link never reveals validity. An explicit agent share can identify the issuer."""
    code, invite_ref = parse_invitation(value, origin)
    if invite_ref is None:
        return handoff(code, origin)
    with database.connect() as c:
        row = lookup_invitation(c, code, time.time())
    if (
        not row
        or not row["remaining"]
        or not hmac.compare_digest(agent_reference(row["id"]), invite_ref)
    ):
        return {
            "status": "unavailable",
            "next_step": "This invitation could not be verified. Stop and check with the sender.",
        }
    return {
        "status": "confirm_on_web",
        "inviter_username": row["username"],
        "viewer_username": viewer_username,
        "confirmation_url": f"{origin or ''}{_ROUTE}{code}",
        "next_step": (
            "Privately show both usernames and the confirmation_url. Ask the owner to check "
            "the accounts on the page and click Send friend request. The inviter then chooses "
            "Accept. No request was sent. Stop here and skip all other setup."
        ),
    }
