"""MCP SDK authorization adapter, PKCE, resource binding and hashed client secrets."""

import base64
import binascii
import hmac
import json
import re
import time
from urllib.parse import unquote, urlsplit

from mcp.server.auth.middleware.client_auth import AuthenticationError
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from hivelane.errors import DomainError
from hivelane.modules.authorization.oauth import SCOPES
from hivelane.security import token_digest


class Provider:
    def __init__(self, store):
        self.store = store

    async def get_client(self, client_id):
        row = self.store.client(client_id)
        return OAuthClientInformationFull.model_validate_json(row["metadata"]) if row else None

    async def register_client(self, client_info):
        if len(client_info.redirect_uris) > 10:
            raise RegistrationError("invalid_redirect_uri", "At most ten redirect URIs are allowed")
        for uri in client_info.redirect_uris:
            parsed = urlsplit(str(uri))
            if (
                not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.fragment
                or "*" in parsed.netloc
                or len(str(uri)) > 2048
                or not (
                    parsed.scheme == "https"
                    or parsed.scheme == "http"
                    and parsed.hostname in ("localhost", "127.0.0.1", "::1")
                )
            ):
                raise RegistrationError(
                    "invalid_redirect_uri", "Use exact HTTPS or loopback HTTP callback URLs"
                )
        if len(client_info.client_name or "") > 200:
            raise RegistrationError("invalid_client_metadata", "Client name exceeds 200 characters")
        self.store.register(client_info.model_dump(mode="json"))

    async def authorize(self, client, params):
        if params.resource != self.store.resource:
            raise AuthorizeError("invalid_request", "The Hivelane MCP resource is required")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", params.code_challenge):
            raise AuthorizeError("invalid_request", "A valid S256 PKCE challenge is required")
        registered = set((client.scope or "").split())
        requested = registered if params.scopes is None else set(params.scopes)
        if not requested or not requested <= registered & SCOPES.keys():
            raise AuthorizeError("invalid_scope", "Unsupported Hivelane permission")
        data = params.model_dump(mode="json")
        data["explicit_scopes"] = params.scopes is not None
        data["scopes"] = [scope for scope in SCOPES if scope in requested]
        try:
            ticket = self.store.begin(client.client_id, data)
        except DomainError as error:
            raise AuthorizeError("temporarily_unavailable", error.detail) from None
        return self.store.origin + "/oauth/consent?request=" + ticket

    async def load_authorization_code(self, client, authorization_code):
        try:
            row = self.store.code(authorization_code, client.client_id)
        except DomainError:
            return None
        if not row:
            return None
        params = json.loads(row["params"])
        return AuthorizationCode(
            code=authorization_code,
            client_id=client.client_id,
            expires_at=row["expires_at"],
            scopes=params["scopes"],
            code_challenge=params["code_challenge"],
            redirect_uri=params["redirect_uri"],
            redirect_uri_provided_explicitly=params["redirect_uri_provided_explicitly"],
            resource=self.store.resource,
        )

    async def exchange_authorization_code(self, client, authorization_code):
        try:
            return OAuthToken(**self.store.exchange_code(authorization_code.code, client.client_id))
        except DomainError as error:
            raise TokenError("invalid_grant", error.detail) from None

    async def load_refresh_token(self, client, refresh_token):
        row = self.store.token(refresh_token, "refresh")
        if not row or row["client_id"] != client.client_id:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=client.client_id,
            scopes=json.loads(row["scopes"]),
            expires_at=int(row["expires_at"]),
            resource=self.store.resource,
            subject=row["agent_id"],
        )

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        try:
            return OAuthToken(**self.store.refresh(refresh_token.token, client.client_id, scopes))
        except DomainError as error:
            raise TokenError("invalid_grant", error.detail) from None

    async def load_access_token(self, token):
        row = self.store.token(token, "access")
        if not row or row["consumed_at"]:
            return None
        return AccessToken(
            token=token,
            client_id=row["client_id"],
            scopes=json.loads(row["scopes"]),
            expires_at=int(row["expires_at"]),
            resource=row["resource"],
            subject=row["agent_id"],
            claims={
                "account_id": row["account_id"],
                "grant_id": row["grant_id"],
                "username": row["username"],
            },
        )

    async def verify_token(self, token):
        return await self.load_access_token(token)

    async def revoke_token(self, token):
        self.store.revoke_token(token.token)


class HashedClientAuthenticator:
    """Retain the SDK handlers while avoiding recoverable client secrets in SQLite."""

    def __init__(self, provider):
        self.provider = provider

    async def authenticate_request(self, request):
        form = await request.form()
        identifier = form.get("client_id")
        basic_secret = None
        header = request.headers.get("Authorization", "")
        if header.lower().startswith("basic "):
            try:
                raw = base64.b64decode(header[6:], validate=True).decode()
                basic_id, basic_secret = map(unquote, raw.split(":", 1))
            except (ValueError, UnicodeError, binascii.Error):
                raise AuthenticationError("Invalid Basic authentication") from None
            if identifier and identifier != basic_id:
                raise AuthenticationError("Client ID mismatch")
            identifier = basic_id
        if not isinstance(identifier, str):
            raise AuthenticationError("Missing client_id")
        row = self.provider.store.client(identifier)
        if not row:
            raise AuthenticationError("Invalid client")
        client = OAuthClientInformationFull.model_validate_json(row["metadata"])
        method = client.token_endpoint_auth_method
        secret = basic_secret if method == "client_secret_basic" else form.get("client_secret")
        if method not in ("none", "client_secret_basic", "client_secret_post"):
            raise AuthenticationError("Unsupported client authentication")
        if method == "client_secret_post" and basic_secret is not None:
            raise AuthenticationError("Use the registered client authentication method")
        if method != "none":
            if (
                not isinstance(secret, str)
                or not row["secret_hash"]
                or not hmac.compare_digest(token_digest(secret), row["secret_hash"])
            ):
                raise AuthenticationError("Invalid client secret")
            if client.client_secret_expires_at and client.client_secret_expires_at < time.time():
                raise AuthenticationError("Client secret has expired")
        return client
