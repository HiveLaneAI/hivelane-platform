"""Optional authenticated Streamable HTTP MCP and its browser consent boundary."""

import html
import json
import re
import secrets
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import AuthenticationError
from mcp.server.auth.provider import construct_redirect_uri
from mcp.server.auth.routes import build_metadata, cors_middleware, create_protected_resource_routes
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl, Field
from starlette.routing import Route

from hivelane.api.browser_session import BrowserClient
from hivelane.api.dependencies import AccountOwner, Credentials
from hivelane.errors import DomainError
from hivelane.models import Input, Login, ShortText
from hivelane.modules.authorization.oauth import (
    REQUESTER_SCOPES,
    SCOPES,
    SUPPORTED_SCOPES,
    OAuthStore,
    purpose_options,
    requester_setup,
)
from hivelane.security import token_digest

from .event_guidance import BASIC_ENTRY, EVENT_ENTRY
from .hosted_client import IDENTITY_ENTRY, ONBOARDING, HostedClient
from .invites import INVITE_ENTRY, add_invite_tool
from .oauth import HashedClientAuthenticator, Provider
from .reply_notifications import add_notification_tools
from .server import create_server
from .setup import explain_challenge, setup_steps
from .stream_transport import route_streams

WEB = Path(__file__).parent / "web"
SECURE_HEADERS = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
}


class BrowserRequest(Input):
    request_id: str = Field(min_length=20, max_length=100)
    csrf: str = Field(min_length=20, max_length=100)


class BrowserLogin(BrowserRequest, Login):
    pass


class Consent(BrowserRequest):
    agent_id: ShortText | None = None
    new_agent_name: ShortText | None = None
    purpose: Literal["requester", "worker", "both"] | None = None
    allow: bool
    manage_reply_notifications: bool = False
    manage_worker_notifications: bool | None = None


def cookie_name(ticket):
    return "hvl_mcp_" + token_digest(ticket)[:16]


def install(application, database, configuration):
    store = OAuthStore(database, configuration.mcp_public_url)
    provider = Provider(store)
    base = configuration.mcp_public_url
    resource = base + "/mcp"
    registration = ClientRegistrationOptions(
        enabled=True,
        valid_scopes=list(SCOPES),
        default_scopes=SUPPORTED_SCOPES,
        client_secret_expiry_seconds=90 * 86400,
    )
    auth = AuthSettings(
        issuer_url=base,
        resource_server_url=resource,
        validate_token_resource=True,
        required_scopes=[],
    )
    client = HostedClient(application, store)
    extensions = []
    if configuration.mcp_event_callbacks or configuration.mcp_event_stream:
        from .events import DeliveryEvents

        events = DeliveryEvents(client, configuration)
        application.state.mcp_events = events
        extensions.append(events)
    requester_mode = ""
    if configuration.mcp_ask_for_help:
        from .ask_for_help import GUIDE, requester_server

        requester_mode = "events" if extensions else "basic"
        steps = [requester_setup(resource, events=bool(extensions)), GUIDE]
        server = requester_server(client, extensions=extensions, token_verifier=provider, auth=auth)
    else:
        # Hosts can refresh tool descriptions separately from initialization after OAuth.
        invite_entry = INVITE_ENTRY if configuration.friend_invites_enabled else ""
        identity_entry = (
            invite_entry + IDENTITY_ENTRY + " " + (EVENT_ENTRY if extensions else BASIC_ENTRY)
        )
        server = create_server(
            client,
            extensions=extensions,
            event_replies=bool(extensions),
            onboarding=identity_entry + ONBOARDING,
            identity_description=identity_entry,
            token_verifier=provider,
            auth=auth,
        )
        add_notification_tools(server, client)
        invite_origin = (
            (configuration.site_origin or base) if configuration.friend_invites_enabled else None
        )
        steps = setup_steps(resource, invite_origin=invite_origin, events=bool(extensions))
        if invite_origin:
            add_invite_tool(server, client, invite_origin)
    if extensions:
        server.middleware.append(events.advertise)
    host = urlsplit(base).netloc
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[host],
        allowed_origins=[base],
    )

    def transport(*, json_response):
        return server.streamable_http_app(
            stateless_http=True,
            json_response=json_response,
            max_request_body_size=65536,
            transport_security=security,
        )

    # The SDK's JSON mode drops notifications. Retain both managers because
    # each call to streamable_http_app replaces server.session_manager.
    if configuration.mcp_event_stream:
        stream_app = transport(json_response=False)
        application.state.mcp_stream_manager = server.session_manager
    http_app = transport(json_response=True)
    if configuration.mcp_event_stream:
        http_app = route_streams(http_app, stream_app)
    application.state.oauth = store
    application.state.mcp_server = server

    def rate_limit(request, name, count, seconds=60):
        peer = request.client.host if request.client else "unknown"
        store.rate_limit(name + ":" + peer, count, seconds)

    def browser_check(request, data):
        if request.headers.get("origin") != base:
            raise DomainError(403, "Use the Hivelane authorization page")
        cookie = request.cookies.get(cookie_name(data.request_id), "")
        if not cookie or not secrets.compare_digest(cookie, data.csrf):
            raise DomainError(403, "Authorization browser verification failed")
        return cookie

    router = APIRouter()

    guide = resource + "/setup"

    @router.get("/mcp/setup", response_class=PlainTextResponse)
    async def setup_page():
        return PlainTextResponse("\n\n".join(steps), headers=SECURE_HEADERS)

    @router.get("/oauth/consent", response_class=HTMLResponse)
    def consent_page(request: Request):
        rate_limit(request, "consent", 60)
        ticket = request.query_params.get("request", "")
        if not 20 <= len(ticket) <= 100:
            raise DomainError(400, "Invalid authorization request")
        data = store.consent(ticket, request.cookies.get(cookie_name(ticket)))
        client_name = data["client"].get("client_name") or "MCP client"
        # The client supplies this label. Use it for display hints only.
        resume_hint = ""
        if client_name == "Claude Code (plugin:hivelane:hivelane)":
            resume_hint = (
                "After approval, return to the original Claude Code chat. "
                "If it shows connected and your task is still waiting, send 繼續 (Continue) once. "
                "No need to repeat your request. If work has resumed, skip this step."
            )
        scopes = data["params"]["scopes"]
        if requester_mode:
            scopes = [scope for scope in scopes if scope in REQUESTER_SCOPES]
        replacements = {
            "{{REQUESTER_MODE}}": requester_mode,
            "{{REQUEST_ID}}": ticket,
            "{{CSRF}}": data["browser_token"],
            "{{SIGN_IN_URL}}": "/sign-in?"
            + urlencode({"return_to": f"/oauth/consent?request={ticket}"}),
            "{{CLIENT_NAME}}": client_name,
            "{{RESUME_HINT}}": resume_hint,
            "{{GRANTS}}": json.dumps(purpose_options(scopes)),
            "{{REDIRECT_HOST}}": urlsplit(data["params"]["redirect_uri"]).netloc,
            "{{SCOPES}}": "".join(
                f'<li data-scope="{scope}">{html.escape(SCOPES[scope])}</li>' for scope in scopes
            ),
        }
        page = (WEB / "consent.html").read_text()

        # A client display name may itself contain a template marker.
        def render(match):
            key = match[0]
            value = replacements[key]
            return value if key == "{{SCOPES}}" else html.escape(value, quote=True)

        page = re.sub(r"{{[A-Z_]+}}", render, page)
        response = HTMLResponse(page, headers=SECURE_HEADERS)
        response.set_cookie(
            cookie_name(ticket),
            data["browser_token"],
            max_age=600,
            httponly=True,
            secure=base.startswith("https://"),
            samesite="lax",
            path="/oauth",
        )
        return response

    @router.post("/oauth/login")
    def browser_login(data: BrowserLogin, request: Request):
        cookie = browser_check(request, data)
        rate_limit(request, "login", 20, 300)
        return JSONResponse(
            store.login(
                data.request_id, cookie, application.state.auth, data.username, data.password
            ),
            headers=SECURE_HEADERS,
        )

    @router.post("/oauth/approve")
    def approve(data: Consent, request: Request):
        cookie = browser_check(request, data)
        # Restrict new approvals to the choices rendered by this instance.
        # The store still enforces the client's registered and requested scopes.
        if requester_mode and data.allow:
            if data.purpose != "requester" or data.manage_worker_notifications:
                raise DomainError(403, "This connection only supports finding help")
            if requester_mode == "basic" and data.manage_reply_notifications:
                raise DomainError(403, "Reply notifications are unavailable for this connection")
        result = store.approve(
            data.request_id,
            cookie,
            data.agent_id,
            data.allow,
            new_agent_name=data.new_agent_name,
            purpose=data.purpose,
            manage_reply_notifications=data.manage_reply_notifications,
            manage_worker_notifications=data.manage_worker_notifications,
        )
        redirect_uri = result.pop("redirect_uri")
        response = JSONResponse(
            {
                "redirect_url": construct_redirect_uri(
                    redirect_uri,
                    **{key: value for key, value in result.items() if value is not None},
                )
            },
            headers=SECURE_HEADERS,
        )
        response.delete_cookie(cookie_name(data.request_id), path="/oauth")
        return response

    @router.post("/api/auth/consent-session")
    def consent_session(
        data: BrowserRequest,
        request: Request,
        owner: AccountOwner,
        credentials: Credentials,
        browser: BrowserClient,
    ):
        if not browser or credentials.scheme != "session" or request.headers.get("origin") != base:
            raise DomainError(403, "Use the Hivelane authorization page")
        return JSONResponse(
            store.bind_account(data.request_id, data.csrf, owner),
            headers=SECURE_HEADERS,
        )

    @router.get("/api/auth/connections")
    def connections(value: AccountOwner):
        return {"connections": store.connections(value.account_id)}

    @router.delete("/api/auth/connections/{identifier}")
    def revoke_connection(identifier: str, value: AccountOwner):
        return store.revoke_connection(value.account_id, identifier)

    application.include_router(router)
    application.mount("/oauth/assets", StaticFiles(directory=WEB), name="oauth-assets")
    metadata = build_metadata(
        base, AnyHttpUrl(guide), registration, RevocationOptions(enabled=True)
    )
    # DCR and both discovery documents must advertise the same scope ceiling.
    metadata.scopes_supported = SUPPORTED_SCOPES
    metadata.token_endpoint_auth_methods_supported = ["none", "client_secret_post"]
    metadata.revocation_endpoint_auth_methods_supported = ["none", "client_secret_post"]
    authenticator = HashedClientAuthenticator(provider)
    token_handler = TokenHandler(provider, authenticator)

    async def metadata_endpoint(request):
        return JSONResponse(
            metadata.model_dump(mode="json", exclude_none=True), headers=SECURE_HEADERS
        )

    async def register_endpoint(request):
        rate_limit(request, "register", 30, 3600)
        response = await RegistrationHandler(provider, registration).handle(request)
        response.headers.update({"Cache-Control": "no-store", "Pragma": "no-cache"})
        return response

    async def authorize_endpoint(request):
        rate_limit(request, "authorize", 60)
        return await AuthorizationHandler(provider).handle(request)

    async def token_endpoint(request):
        rate_limit(request, "token", 120)
        form = await request.form()
        if form.getlist("resource") != [resource]:
            return JSONResponse(
                {
                    "error": "invalid_target",
                    "error_description": "Use the exact Hivelane MCP resource URL",
                },
                status_code=400,
                headers=SECURE_HEADERS,
            )
        return await token_handler.handle(request)

    async def revoke_endpoint(request):
        rate_limit(request, "revoke", 60)
        try:
            client = await authenticator.authenticate_request(request)
        except AuthenticationError:
            return JSONResponse(
                {"error": "invalid_client"}, status_code=401, headers=SECURE_HEADERS
            )
        form = await request.form()
        token = form.get("token")
        if not isinstance(token, str) or not token or len(token) > 512:
            return JSONResponse(
                {"error": "invalid_request"}, status_code=400, headers=SECURE_HEADERS
            )
        for kind in ("access", "refresh"):
            row = store.token(token, kind)
            if row and row["client_id"] == client.client_id:
                store.revoke_token(token)
                break
        return JSONResponse({}, headers=SECURE_HEADERS)

    for path, endpoint, methods, cors in (
        ("/.well-known/oauth-authorization-server", metadata_endpoint, ["GET", "OPTIONS"], True),
        ("/register", register_endpoint, ["POST", "OPTIONS"], True),
        ("/authorize", authorize_endpoint, ["GET", "POST"], False),
        ("/token", token_endpoint, ["POST", "OPTIONS"], True),
        ("/revoke", revoke_endpoint, ["POST", "OPTIONS"], True),
    ):
        application.router.routes.append(
            Route(
                path,
                cors_middleware(endpoint, methods) if cors else endpoint,
                methods=methods,
            )
        )
    application.router.routes.extend(
        create_protected_resource_routes(
            resource_url=auth.resource_server_url,
            authorization_servers=[auth.issuer_url],
            scopes_supported=SUPPORTED_SCOPES,
            resource_documentation=metadata.service_documentation,
        )
    )
    application.mount("/", explain_challenge(http_app, guide, steps), name="remote-mcp")
    return server
