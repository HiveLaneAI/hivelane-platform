import asyncio
import sqlite3
from contextlib import AsyncExitStack, asynccontextmanager
from xml.sax.saxutils import escape

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    JSONResponse,
    PlainTextResponse,
    Response,
)

from hivelane.adapters.facebook_profile import FacebookProfile
from hivelane.adapters.google_people import GooglePeople
from hivelane.adapters.indexers.remote import RemoteEngine
from hivelane.adapters.web_client import apply_cache_policy, mount_web_client
from hivelane.api import router
from hivelane.auth import Auth
from hivelane.config import Settings
from hivelane.connectors.activity import SourceActivity
from hivelane.connectors.registry import selected_connectors
from hivelane.db import Database
from hivelane.delivery import DeliveryWorker
from hivelane.discovery import Discovery
from hivelane.endpoints import EndpointStore
from hivelane.errors import DomainError
from hivelane.infrastructure.indexer_secrets import IndexerSecrets
from hivelane.middleware import RequestLimits
from hivelane.modules.authorization.service import AuthorizedData
from hivelane.modules.commerce.service import Orders
from hivelane.modules.evaluation.service import EvaluationService
from hivelane.modules.evidence.service import Evidence
from hivelane.modules.hosted.runner import recover_disabled
from hivelane.modules.hosted.service import Hosted
from hivelane.modules.identity.community import Community
from hivelane.modules.identity.email_access import EmailAccess
from hivelane.modules.identity.facebook_import import FacebookImport
from hivelane.modules.identity.google_import import GoogleImport
from hivelane.modules.identity.google_signin import GoogleSignIn
from hivelane.modules.indexers.service import Indexers
from hivelane.modules.matching.service import Matching
from hivelane.modules.messaging.attachments import Attachments
from hivelane.modules.operations import Operations
from hivelane.store import Store
from hivelane.workflows.platform_contact import PlatformContact
from hivelane.workflows.worker_connection_check import WorkerConnectionCheck


def create_app(settings: Settings | None = None) -> FastAPI:
    configuration = settings or Settings.from_environment()
    database = Database(configuration.database_path)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        database.initialize()
        if not application.state.hosted.enabled:
            recover_disabled(database)
        if configuration.mcp_public_url and configuration.delivery_enabled:
            from hivelane.modules.messaging.event_routes import clear_disconnected_streams

            with database.connect() as c:
                clear_disconnected_streams(c)
        sync = application.state.google_import.sync
        sync.initialize()
        sync.sweep()
        stopped = asyncio.Event()
        maintenance = asyncio.gather(
            sync.run(stopped),
            application.state.source_activity.run(stopped),
            application.state.hosted.run(stopped),
        )
        task = None
        if configuration.delivery_enabled:
            task = asyncio.create_task(
                DeliveryWorker(
                    database,
                    configuration.bot_config or configuration.data_dir / "bot-endpoints.json",
                    approved_urls=configuration.webhook_endpoints,
                    events=application.state.mcp_events,
                    concurrency=configuration.delivery_concurrency,
                ).run(stopped)
            )
        async with AsyncExitStack() as stack:
            if configuration.mcp_public_url:
                await stack.enter_async_context(application.state.mcp_server.session_manager.run())
                if configuration.mcp_event_stream:
                    await stack.enter_async_context(application.state.mcp_stream_manager.run())
            try:
                yield
            finally:
                stopped.set()
                await maintenance
                if task:
                    await task

    application = FastAPI(title="hivelane", version="0.2.0", lifespan=lifespan)
    application.state.auth = Auth(database)
    application.state.hosted = Hosted(database, configuration)
    application.state.mcp_events = None
    application.state.email_access = EmailAccess(database, configuration)
    application.state.community = Community(database)
    application.state.facebook_import = FacebookImport(database, FacebookProfile(configuration))
    google = GooglePeople(configuration)
    application.state.google_import = GoogleImport(database, google)
    application.state.google_signin = GoogleSignIn(database, google)
    application.state.operations = Operations(database)
    application.state.endpoints = EndpointStore(
        configuration.bot_config or configuration.data_dir / "bot-endpoints.json",
        configuration.webhook_endpoints,
    )
    application.state.store = Store(database, application.state.endpoints)
    application.state.discovery = Discovery(database)
    application.state.catalog = application.state.store.catalog
    application.state.messaging = application.state.store.messaging
    application.state.attachments = Attachments(database, application.state.endpoints)
    application.state.contact = application.state.store.contact
    application.state.matching = application.state.discovery.matching
    application.state.board = application.state.discovery.board
    application.state.data = AuthorizedData(database, application.state.catalog)
    application.state.evidence = Evidence(
        database, selected_connectors(configuration.source_connectors)
    )
    application.state.source_activity = SourceActivity(
        database, application.state.evidence, application.state.google_import.sync
    )
    application.state.indexers = Indexers(
        database,
        RemoteEngine(
            allowed_hosts=configuration.indexer_hosts,
            allow_loopback=configuration.indexer_allow_loopback,
            current_hosts=application.state.operations.indexer_hosts,
        ),
        IndexerSecrets(configuration.data_dir / "indexer-secrets.json"),
    )
    application.state.platform_matching = Matching(
        database, application.state.indexers, application.state.data
    )
    application.state.platform_contact = PlatformContact(
        database, application.state.platform_matching, application.state.contact
    )
    application.state.orders = Orders(database)
    application.state.evaluation = EvaluationService(database)
    application.state.settings = configuration
    application.state.worker_check = WorkerConnectionCheck(
        database,
        application.state.endpoints,
        configuration.delivery_enabled,
        events_enabled=bool(configuration.mcp_event_callbacks or configuration.mcp_event_stream),
    )
    availability = application.state.worker_check.availability
    availability.mode = configuration.worker_availability
    availability.heartbeat_seconds = configuration.worker_heartbeat_seconds
    availability.verification_seconds = configuration.worker_verification_seconds
    database.worker_availability = availability
    application.add_middleware(RequestLimits)
    application.include_router(router)
    if configuration.web_dir is not None:
        mount_web_client(application, configuration)
    else:

        @application.get("/", include_in_schema=False)
        def api_home():
            return {"service": "hivelane", "health": "/health", "schema": "/openapi.json"}

    @application.get("/robots.txt", include_in_schema=False)
    def robots():
        if not configuration.site_origin:
            return PlainTextResponse("User-agent: *\nDisallow: /\n")
        return PlainTextResponse(
            f"User-agent: *\nAllow: /\nSitemap: {configuration.site_origin}/sitemap.xml\n"
        )

    @application.get("/sitemap.xml", include_in_schema=False)
    def sitemap():
        if not configuration.site_origin:
            return Response(status_code=404)
        origin = escape(configuration.site_origin)
        return Response(
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"<url><loc>{origin}/</loc></url><url><loc>{origin}/privacy</loc></url></urlset>",
            media_type="application/xml",
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {key: item[key] for key in ("loc", "type", "msg")} for item in error.errors()
                ]
            },
        )

    @application.exception_handler(DomainError)
    async def domain_error(_: Request, error: DomainError):
        return JSONResponse(status_code=error.status_code, content={"detail": error.detail})

    @application.exception_handler(sqlite3.Error)
    async def database_error(_: Request, error: sqlite3.Error):
        return JSONResponse(
            status_code=503, content={"detail": "The database is temporarily unavailable"}
        )

    @application.middleware("http")
    async def response_headers(request: Request, call_next):
        # Creem appends customer and signature fields to browser returns. Drop
        # them on the ASGI scope before routing and Uvicorn access logging.
        if request.scope["path"].startswith("/api/v1/credits/top-ups/return/"):
            request.scope["query_string"] = b""
        origin = request.headers.get("origin")
        allowed_origins = {f"{request.url.scheme}://{request.url.netloc}"}
        allowed_origins.update(
            origin
            for origin in (
                configuration.mcp_public_url,
                configuration.facebook_profile_origin,
                configuration.google_profile_origin,
            )
            if origin
        )
        if origin and origin not in allowed_origins:
            return JSONResponse(
                status_code=403,
                content={"detail": "Cross-site requests are not allowed"},
                headers={"Cache-Control": "no-store"},
            )
        response = await call_next(request)
        apply_cache_policy(request, response)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path not in {
            "/",
            "/privacy",
            "/robots.txt",
            "/sitemap.xml",
            "/assets/brand/hivelane-favicon.png",
            "/assets/brand/hivelane-favicon.svg",
        }:
            response.headers["X-Robots-Tag"] = "noindex"
        return response

    @application.get("/health")
    def health() -> JSONResponse:
        try:
            database.check()
        except (sqlite3.Error, OSError):
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable", "service": "hivelane", "database": "unavailable"},
            )
        return JSONResponse(content={"status": "ok", "service": "hivelane", "database": "ok"})

    if configuration.mcp_public_url:
        from hivelane.adapters.mcp.http import install

        install(application, database, configuration)
        if configuration.mcp_event_stream:
            from hivelane.adapters.mcp.stream_transport import ConfirmEventWrites

            application.add_middleware(ConfirmEventWrites)
    return application
