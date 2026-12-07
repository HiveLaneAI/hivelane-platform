import json
import logging
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


class ConfigurationError(Exception):
    pass


def validate_endpoint(value: dict) -> tuple[str, str]:
    try:
        url, token = value["url"], value["token"]
        parsed = urlsplit(url)
        if (
            not isinstance(value.get("enabled"), bool)
            or parsed.scheme != "https"
            or parsed.hostname != "api2.cursor.sh"
            or parsed.port not in (None, 443)
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or not re.fullmatch(r"/automations/webhook/[a-fA-F0-9-]{36}", parsed.path)
            or not isinstance(token, str)
            or not 32 <= len(token) <= 512
            or any(ord(character) < 33 or ord(character) > 126 for character in token)
        ):
            raise ConfigurationError()
        return url, token
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ConfigurationError() from None


def load_endpoint(
    path: Path | None, agent_id: str, *, revision: str | None = None, legacy: str | None = None
) -> tuple[str, str]:
    try:
        if path is None or path.stat().st_size > 65536:
            raise ConfigurationError()
        if os.name == "posix" and path.stat().st_mode & 0o077:
            raise ConfigurationError()
        entries = json.loads(path.read_text())
        value = entries[agent_id if agent_id in entries or legacy is None else legacy]
        if value.get("enabled") is not True:
            raise ConfigurationError()
        if revision is not None and revision != value.get("revision", "legacy"):
            raise ConfigurationError()
        return validate_endpoint(value)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ConfigurationError() from None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def send_webhook(url: str, token: str, payload: dict) -> int:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        error.close()
        return error.code
