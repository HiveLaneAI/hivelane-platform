"""Optional same-origin hosting for a separately supplied browser client."""

import re
from urllib.parse import urlencode

from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers

from hivelane.config import FACEBOOK_PROFILE_CALLBACK, GOOGLE_PROFILE_CALLBACK


async def _send_static(app, scope, receive, send):
    # Limit compression to static files. Preserve byte ranges and opt-outs such as
    # gzip;q=0, which would otherwise pass Starlette's substring check.
    headers = Headers(scope=scope)
    encodings = headers.get("accept-encoding", "").split(",")
    if "range" not in headers and any(item.strip() == "gzip" for item in encodings):
        app = GZipMiddleware(app, minimum_size=512, compresslevel=5)
    await app(scope, receive, send)


class _WebFile(FileResponse):
    async def __call__(self, scope, receive, send):
        await _send_static(super().__call__, scope, receive, send)


class _WebAssets(StaticFiles):
    async def __call__(self, scope, receive, send):
        await _send_static(super().__call__, scope, receive, send)


# A build publishes a separate directory for each immutable module graph.
# Require a successful static response. A URL suffix or query alone is insufficient.
_IMMUTABLE_PATH = re.compile(
    r"/assets/immutable/[0-9a-f]{64}/(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_.-]+\.(?:js|css|woff2)"
)


def apply_cache_policy(request, response):
    response.headers["Cache-Control"] = "no-store"
    if (
        isinstance(request.scope.get("endpoint"), _WebAssets)
        and request.method in {"GET", "HEAD"}
        and response.status_code in {200, 304}
        and "set-cookie" not in response.headers
        and _IMMUTABLE_PATH.fullmatch(request.url.path)
    ):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        # GZipMiddleware only adds Vary to the compressed representation.
        vary = response.headers.get("Vary", "").lower().split(",")
        if "accept-encoding" not in (field.strip() for field in vary):
            response.headers.add_vary_header("Accept-Encoding")


def mount_web_client(application, configuration):
    web = configuration.web_dir.resolve()
    if configuration.data_dir.resolve().is_relative_to(web):
        raise ValueError("HIVELANE_WEB_DIR must not expose HIVELANE_DATA_DIR")
    if not (web / "index.html").is_file():
        raise ValueError("HIVELANE_WEB_DIR must point to the frontend's public directory")

    def fallback_brand(name):
        path = web / "brand" / name
        if not path.is_file() or not path.resolve().is_relative_to(web):
            return JSONResponse({"detail": "Asset not found"}, status_code=404)
        return _WebFile(path)

    @application.get("/assets/brand/{name}", include_in_schema=False)
    def brand_asset(name: str):
        allowed = {
            "hivelane-lockup-on-light.svg",
            "hivelane-lockup-on-dark.svg",
            "hivelane-favicon.svg",
            "hivelane-favicon.png",
        }
        if name == "google-g.png":
            return fallback_brand(name)
        if name not in allowed:
            return JSONResponse({"detail": "Asset not found"}, status_code=404)
        override = configuration.data_dir / "branding" / name
        if override.is_file() and not override.is_symlink():
            return _WebFile(override)
        return fallback_brand(name)

    application.mount("/assets", _WebAssets(directory=web), name="assets")

    if (web / "desk").is_dir() and (web / "desk").resolve().is_relative_to(web):
        application.mount("/desk", _WebAssets(directory=web / "desk", html=True), name="desk")

    def web_page(name):
        page = web / name
        if not page.is_file() or not page.resolve().is_relative_to(web):
            return JSONResponse({"detail": "Frontend page not found"}, status_code=404)
        images = "img-src 'self' data: https://*.googleusercontent.com"
        billing_policy = ""
        if name == "index.html" and configuration.billing.enabled:
            prefix = "sandbox-" if configuration.billing.environment == "sandbox" else ""
            cdn = f"https://{prefix}cdn.paddle.com/paddle/v2/"
            images += f" {cdn}assets/images/"
            billing_policy = (
                "; script-src 'self' https://cdn.paddle.com/paddle/v2/paddle.js"
                # Paddle.js v2 injects one static spinner keyframe and positions the iframe
                # with style attributes. Keep all other inline stylesheets blocked.
                f"; style-src 'self' {cdn}assets/css/"
                " 'sha256-DZJGI9GW1KarnkjWFGQEtAWrfY4TQZwE9gIsAtq6sTk='"
                "; style-src-attr 'unsafe-inline'"
                f"; frame-src 'self' {cdn}error.html https://{prefix}buy.paddle.com"
                f" https://{prefix}create-checkout.paddle.com"
                f"; connect-src 'self' https://{prefix}api.paddle.com"
                f" https://{prefix}create-checkout.paddle.com https://{prefix}buy.paddle.com"
                " https://cdn.paddle.com"
            )
        return _WebFile(
            page,
            headers={
                "Content-Security-Policy": "default-src 'self'; base-uri 'none'; "
                f"{images}; "
                "frame-ancestors 'none'; form-action 'self'" + billing_policy,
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
