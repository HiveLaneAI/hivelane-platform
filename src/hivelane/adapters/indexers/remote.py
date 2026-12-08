"""Bounded HTTPS calls with host allowlisting, IP pinning, and no redirects."""

import http.client
from urllib.parse import urlsplit

from pydantic import ValidationError

from hivelane.contracts.indexer_v1 import MatchResult
from hivelane.errors import DomainError
from hivelane.infrastructure.http_transport import ForbiddenAddress, pinned_connection


class RemoteEngine:
    def __init__(self, allowed_hosts=(), allow_loopback=False, *, current_hosts=None):
        self.allowed_hosts = set(allowed_hosts)
        self.allow_loopback = allow_loopback
        self.current_hosts = current_hosts

    def validate(self, url):
        try:
            parsed = urlsplit(url)
            if (
                parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or not parsed.path
            ):
                raise ValueError()
            local = self.allow_loopback and parsed.hostname in ("127.0.0.1", "localhost", "::1")
            hosts = (
                self.current_hosts(self.allowed_hosts) if self.current_hosts else self.allowed_hosts
            )
            if not local and (
                parsed.scheme != "https"
                or parsed.port not in (None, 443)
                or parsed.hostname not in hosts
            ):
                raise ValueError()
            if local and parsed.scheme not in ("http", "https"):
                raise ValueError()
            return parsed, local
        except (ValueError, TypeError):
            raise DomainError(
                422, "Use an HTTPS Indexer endpoint on an administrator-approved host"
            ) from None

    def match(self, endpoint, token, request):
        parsed, local = self.validate(endpoint)
        connection = None
        try:
            connection = pinned_connection(parsed, loopback=local)
            headers = {"Content-Type": "application/json", "Idempotency-Key": request.invocation_id}
            if token:
                headers["Authorization"] = "Bearer " + token
            connection.request(
                "POST", parsed.path, body=request.model_dump_json().encode(), headers=headers
            )
            response = connection.getresponse()
            if response.status != 200:
                raise DomainError(502, "Indexer returned a non-success status")
            body = response.read(131073)
            if len(body) > 131072:
                raise DomainError(502, "Indexer response exceeded the size limit")
            return MatchResult.model_validate_json(body)
        except ForbiddenAddress:
            raise DomainError(502, "Indexer endpoint resolved to a forbidden address") from None
        except DomainError:
            raise
        except (OSError, TimeoutError, http.client.HTTPException, ValidationError, ValueError):
            raise DomainError(502, "Indexer call failed or returned an invalid contract") from None
        finally:
            if connection:
                connection.close()
