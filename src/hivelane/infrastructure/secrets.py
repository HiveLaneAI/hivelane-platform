import json
import os
import secrets
import threading
from pathlib import Path
from typing import NamedTuple

from hivelane.adapters.delivery.grok import (
    ConfigurationError,
    delivery_revision,
    endpoint_revision,
    validate_endpoint,
)
from hivelane.errors import DomainError


class DeliveryRoute(NamedTuple):
    key: str
    revision: str
    check_revision: str


class EndpointStore:
    """Private, atomically replaced configuration for authorized endpoint operations."""

    def __init__(self, path: Path, approved_urls=()):
        self.approved_urls = approved_urls
        self.path = path
        self.lock = threading.Lock()

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            if self.path.stat().st_size > 65536:
                raise ConfigurationError()
            if os.name == "posix" and self.path.stat().st_mode & 0o077:
                raise ConfigurationError()
            result = json.loads(self.path.read_text())
            if not isinstance(result, dict):
                raise ConfigurationError()
            return result
        except (OSError, ValueError, ConfigurationError):
            raise DomainError(
                503, "Connection settings are temporarily unavailable. Contact an administrator."
            ) from None

    def status(self, agent_id: str) -> dict:
        with self.lock:
            entry = self._read().get(agent_id)
        return {
            "configured": entry is not None,
            "url": entry.get("url", "") if entry else "",
            "enabled": bool(entry and entry.get("enabled")),
            "key_saved": bool(entry and entry.get("token")),
        }

    def delivery_targets(self) -> dict[str, str]:
        return {key: route.key for key, route in self.delivery_routes().items()}

    def delivery_routes(self) -> dict[str, DeliveryRoute]:
        return self.route_snapshot()[1]

    def route_snapshot(self) -> tuple[set[str], dict[str, DeliveryRoute]]:
        """Snapshot enabled routes without exposing credentials."""
        with self.lock:
            entries = self._read()
        result = {}
        for key, entry in entries.items():
            try:
                if entry.get("enabled") is True:
                    validate_endpoint(entry, self.approved_urls)
                    result[key] = DeliveryRoute(
                        key, delivery_revision(entry), endpoint_revision(entry)
                    )
            except (ConfigurationError, AttributeError):
                continue
        return set(entries), result

    def enabled_revision(self, agent_id: str) -> str | None:
        with self.lock:
            entry = self._read().get(agent_id)
        try:
            if entry and entry.get("enabled") is True:
                validate_endpoint(entry, self.approved_urls)
                return endpoint_revision(entry)
        except (ConfigurationError, AttributeError):
            pass
        return None

    def save(
        self,
        agent_id: str,
        url: str,
        token: str | None,
        enabled: bool,
        *,
        create_only: bool = False,
        reverify: bool = False,
    ) -> dict:
        with self.lock:
            entries = self._read()
            previous = entries.get(agent_id, {})
            if create_only and previous:
                if (previous.get("url"), previous.get("token"), previous.get("enabled")) != (
                    url,
                    token,
                    enabled,
                ):
                    raise DomainError(
                        409, "This endpoint already has settings. Review them in Hivelane."
                    )
                if not reverify:
                    return {"saved": True, "enabled": enabled, "key_saved": True}
            if token is None and url == previous.get("url"):
                token = previous.get("token")
            value = {"url": url, "token": token, "enabled": enabled}
            try:
                validate_endpoint(value, self.approved_urls)
            except ConfigurationError:
                raise DomainError(
                    422, "A supported webhook URL and Bearer key are required"
                ) from None
            value["revision"] = (
                endpoint_revision(previous)
                if not reverify
                and all(previous.get(key) == value[key] for key in ("url", "token", "enabled"))
                else secrets.token_hex(12)
            )
            entries[agent_id] = value
            self._replace(entries)
        return {"saved": True, "enabled": enabled, "key_saved": True}

    def remove_agents(self, agent_ids):
        """Remove both kinds of route in one replacement of the private store."""
        with self.lock:
            entries = self._read()
            before = len(entries)
            for agent in agent_ids:
                entries.pop(agent, None)
                entries.pop("reply:" + agent, None)
            if len(entries) != before:
                self._replace(entries)

    def _replace(self, entries):
        payload = json.dumps(entries)
        if len(payload) > 65536:
            raise DomainError(503, "Connection settings storage is full")
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + "." + secrets.token_hex(8) + ".tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as stream:
                stream.write(payload)
            os.replace(temporary, self.path)
        except OSError:
            raise DomainError(503, "Unable to save connection settings") from None
        finally:
            temporary.unlink(missing_ok=True)
