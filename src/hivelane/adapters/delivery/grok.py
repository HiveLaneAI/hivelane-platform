import hashlib
import http.client
import json
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from hivelane.adapters.delivery import claude
from hivelane.infrastructure.http_transport import ForbiddenAddress, pinned_connection

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


class ConfigurationError(Exception):
    pass


def _claude_trigger(url: str, hostname: str | None) -> bool:
    if (hostname or "").rstrip(".") != "api.anthropic.com":
        return False
    # Even an operator allowlist entry cannot turn this into a generic API proxy.
    if not claude.TRIGGER.fullmatch(url):
        raise ConfigurationError()
    return True


def validate_endpoint(value: dict, approved_urls=()) -> tuple[str, str]:
    try:
        url, token = value["url"], value["token"]
        parsed = urlsplit(url)
        trigger = _claude_trigger(url, parsed.hostname)
        hosted = parsed.hostname == "api2.cursor.sh" and re.fullmatch(
            r"/automations/webhook/[a-fA-F0-9-]{36}", parsed.path
        )
        # Local demos must explicitly register the exact loopback URL, including its port.
        local = parsed.hostname == "127.0.0.1" and parsed.scheme == "http" and url in approved_urls
        if (
            not isinstance(value.get("enabled"), bool)
            or not (trigger or hosted or url in approved_urls)
            or not local
            and (parsed.scheme != "https" or parsed.port not in (None, 443))
            or not parsed.hostname
            or not parsed.path.startswith("/")
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or any(ord(ch) < 33 or ord(ch) > 126 for ch in url)
            or not isinstance(token, str)
            or not 32 <= len(token) <= 512
            or any(ord(character) < 33 or ord(character) > 126 for character in token)
        ):
            raise ConfigurationError()
        return url, token
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ConfigurationError() from None


def endpoint_revision(value: dict) -> str:
    # Hand-managed files may lack a revision. Bind those to their exact credentials too.
    if value.get("revision"):
        return value["revision"]
    return hashlib.sha256(json.dumps([value["url"], value["token"]]).encode()).hexdigest()[:24]


def delivery_revision(value: dict) -> str:
    # Include credentials even if a manually edited file reuses an old revision.
    fields = [endpoint_revision(value), value["url"], value["token"]]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def load_endpoint(
    path: Path | None,
    agent_id: str,
    *,
    revision: str | None = None,
    legacy: str | None = None,
    approved_urls=(),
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
        if revision is not None and revision != delivery_revision(value):
            raise ConfigurationError()
        return validate_endpoint(value, approved_urls)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ConfigurationError() from None


def send_webhook(url: str, token: str, payload: dict) -> int:
    parsed = urlsplit(url)
    trigger = _claude_trigger(url, parsed.hostname)
    local = parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
    if parsed.scheme != "https" and not local:
        raise ConfigurationError()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    if trigger:
        headers["anthropic-version"] = claude.VERSION
        payload = claude.trigger_body(payload)
    try:
        connection = pinned_connection(parsed, loopback=local)
    except ForbiddenAddress:
        raise ConfigurationError() from None
    try:
        connection.request(
            "POST",
            parsed.path,
            body=json.dumps(payload, ensure_ascii=False).encode(),
            headers=headers,
        )
        response = connection.getresponse()
        if trigger and response.status == 429:
            raise claude.RateLimited(response.getheader("Retry-After"))
        return response.status
    except http.client.HTTPException as error:
        raise OSError("Webhook transport failed") from error
    finally:
        connection.close()
