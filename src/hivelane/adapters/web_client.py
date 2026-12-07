"""Optional same-origin hosting for a separately supplied browser client."""

from urllib.parse import urlencode

from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from hivelane.config import FACEBOOK_PROFILE_CALLBACK, GOOGLE_PROFILE_CALLBACK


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
        return FileResponse(path)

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
            return FileResponse(override)
        return fallback_brand(name)

    application.mount("/assets", StaticFiles(directory=web), name="assets")

    if (web / "desk").is_dir() and (web / "desk").resolve().is_relative_to(web):
        application.mount("/desk", StaticFiles(directory=web / "desk", html=True), name="desk")

    def web_page(name):
        page = web / name
        if not page.is_file() or not page.resolve().is_relative_to(web):
            return JSONResponse({"detail": "Frontend page not found"}, status_code=404)
        return FileResponse(
            page,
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
