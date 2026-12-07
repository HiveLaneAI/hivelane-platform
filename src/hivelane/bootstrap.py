import asyncio
import sqlite3
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode
from xml.sax.saxutils import escape

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles

from hivelane.adapters.facebook_profile import FacebookProfile
from hivelane.adapters.google_people import GooglePeople
from hivelane.adapters.indexers.remote import RemoteEngine
from hivelane.api import router
from hivelane.auth import Auth
from hivelane.config import FACEBOOK_PROFILE_CALLBACK, GOOGLE_PROFILE_CALLBACK, Settings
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
        sync = application.state.google_import.sync
        sync.initialize()
        sync.sweep()
        stopped = asyncio.Event()
        maintenance = asyncio.create_task(sync.run(stopped))
        task = None
        if configuration.delivery_enabled:
            task = asyncio.create_task(
                DeliveryWorker(
                    database,
                    configuration.bot_config or configuration.data_dir / "bot-endpoints.json",
                ).run(stopped)
            )
        async with AsyncExitStack() as stack:
            if configuration.mcp_public_url:
                await stack.enter_async_context(application.state.mcp_server.session_manager.run())
            try:
                yield
            finally:
                stopped.set()
                await maintenance
                if task:
                    await task

    application = FastAPI(title="hivelane", version="0.2.0", lifespan=lifespan)
    application.state.auth = Auth(database)
    application.state.email_access = EmailAccess(database, configuration)
    application.state.community = Community(database)
    application.state.facebook_import = FacebookImport(database, FacebookProfile(configuration))
    application.state.google_import = GoogleImport(database, GooglePeople(configuration))
    application.state.google_signin = GoogleSignIn(database, application.state.google_import)
    application.state.operations = Operations(database)
    application.state.store = Store(database)
    application.state.discovery = Discovery(database)
    application.state.catalog = application.state.store.catalog
    application.state.messaging = application.state.store.messaging
    application.state.attachments = Attachments(database)
    application.state.contact = application.state.store.contact
    application.state.matching = application.state.discovery.matching
    application.state.board = application.state.discovery.board
    application.state.data = AuthorizedData(database, application.state.catalog)
    application.state.evidence = Evidence(database)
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
    application.state.endpoints = EndpointStore(
        configuration.bot_config or configuration.data_dir / "bot-endpoints.json"
    )
    application.state.worker_check = WorkerConnectionCheck(
        database, application.state.endpoints, configuration.delivery_enabled
    )
    application.add_middleware(RequestLimits)
    application.include_router(router)
    web = Path(__file__).parent / "web"

    @application.get("/assets/brand/{name}", include_in_schema=False)
    def brand_asset(name: str):
        allowed = {
            "hivelane-lockup-on-light.svg",
            "hivelane-lockup-on-dark.svg",
            "hivelane-favicon.svg",
            "hivelane-favicon.png",
        }
        if name == "google-g.png":
            return FileResponse(web / "brand" / name)
        if name not in allowed:
            return JSONResponse({"detail": "Asset not found"}, status_code=404)
        override = configuration.data_dir / "branding" / name
        return FileResponse(
            override if override.is_file() and not override.is_symlink() else web / "brand" / name
        )

    application.mount("/assets", StaticFiles(directory=web), name="assets")

    def web_page(name):
        return FileResponse(
            web / name,
            headers={
                "Content-Security-Policy": "default-src 'self'; base-uri 'none'; "
                "img-src 'self' https://*.googleusercontent.com; "
                "frame-ancestors 'none'; form-action 'self'",
            },
        )

    @application.get("/", include_in_schema=False)
    def home(account: str | None = None):
        if account:
            return RedirectResponse("/sign-in?" + urlencode({"account": account}), status_code=302)
        return web_page("landing.html")

    @application.get("/privacy", include_in_schema=False)
    def privacy():
        return web_page("privacy.html")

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

    @application.get("/app", include_in_schema=False)
    @application.get("/sign-in", include_in_schema=False)
    def workspace():
        return web_page("index.html")

    @application.get(FACEBOOK_PROFILE_CALLBACK, include_in_schema=False)
    def facebook_callback():
        return web_page("facebook-callback.html")

    @application.get(GOOGLE_PROFILE_CALLBACK, include_in_schema=False)
    def google_callback():
        return web_page("google-callback.html")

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
                status_code=403, content={"detail": "Cross-site requests are not allowed"}
            )
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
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
    return application
