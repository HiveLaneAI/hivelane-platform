"""Opt-in owner sessions for the same-origin web client; API Bearers stay unchanged."""

import time
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response

from hivelane.modules.identity.settings import record_browser_login

COOKIE_NAME = "hivelane_session"
COOKIE_PATH = "/api"


def browser_client(request: Request) -> bool:
    if request.headers.get("x-hivelane-client") != "browser":
        return False
    # A cross-origin browser cannot send this custom header without a CORS preflight.
    # Also reject same-site sibling origins; global middleware validates Origin.
    if request.headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
        raise HTTPException(403, "Use the Hivelane webpage for this browser session")
    return True


BrowserClient = Annotated[bool, Depends(browser_client)]


def secure_cookie(request: Request) -> bool:
    public_url = request.app.state.settings.mcp_public_url or ""
    return (
        public_url.startswith("https://")
        or request.url.scheme == "https"
        or request.url.hostname not in ("localhost", "127.0.0.1", "::1")
    )


def session_result(
    request: Request, response: Response, result: dict, browser: bool, *, authenticated=True
) -> dict:
    if not browser:
        return result
    record_browser_login(
        request.app.state.auth.database,
        result["access_token"],
        request.headers.get("User-Agent", ""),
        authenticated,
    )
    previous = request.cookies.get(COOKIE_NAME)
    if previous and previous != result["access_token"]:
        request.app.state.auth.logout(previous)
    response.set_cookie(
        COOKIE_NAME,
        result["access_token"],
        max_age=max(0, int(result["expires_at"] - time.time())),
        httponly=True,
        secure=secure_cookie(request),
        samesite="strict",
        path=COOKIE_PATH,
    )
    return {key: value for key, value in result.items() if key != "access_token"}


def clear_session(request: Request, response: Response):
    response.delete_cookie(
        COOKIE_NAME,
        path=COOKIE_PATH,
        httponly=True,
        secure=secure_cookie(request),
        samesite="strict",
    )
