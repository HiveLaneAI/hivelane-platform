import secrets
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import StringConstraints

from hivelane.api.browser_session import (
    COOKIE_NAME,
    BrowserClient,
    clear_session,
    secure_cookie,
    session_result,
)
from hivelane.api.dependencies import AccountOwner, Actor, Credentials, Owner, principal
from hivelane.api.routers.owner_settings import (
    Confirmation,
    EmailVerify,
    SettingsOwner,
    SignupUsername,
)
from hivelane.auth import Principal
from hivelane.errors import DomainError
from hivelane.models import (
    ChangePassword,
    Input,
    Login,
    Password,
)
from hivelane.modules.authorization.oauth import connection_config
from hivelane.modules.commerce import turns
from hivelane.modules.identity.google_signin import STATE_SECONDS
from hivelane.modules.identity.members import register_password

router = APIRouter()
GOOGLE_BROWSER_COOKIE = "hivelane_google_browser"
GOOGLE_BROWSER_PATH = "/api/auth/google"


class EmailStart(Input):
    email: Annotated[str, StringConstraints(max_length=254)]
    purpose: Literal["register", "login"]


class PasswordRegistration(Input):
    username: SignupUsername
    password: Password


class Registration(Input):
    registration_token: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]
    username: SignupUsername
    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=72)
    ]


class GoogleSignInCallback(Input):
    state: Annotated[str, StringConstraints(pattern=r"^sso_(contacts\.)?[A-Za-z0-9_-]{43}$")]
    code: Annotated[str, StringConstraints(min_length=1, max_length=4096)]


def google_browser(request, response, account_id=None):
    key = request.cookies.get(GOOGLE_BROWSER_COOKIE) or secrets.token_urlsafe(32)
    url = request.app.state.google_signin.start(key, account_id)
    response.set_cookie(
        GOOGLE_BROWSER_COOKIE,
        key,
        max_age=STATE_SECONDS,
        httponly=True,
        secure=secure_cookie(request),
        samesite="strict",
        path=GOOGLE_BROWSER_PATH,
    )
    return {"authorization_url": url}


@router.get("/auth/google")
def google_signin_enabled(request: Request):
    return {"enabled": request.app.state.google_signin.enabled}


@router.post("/auth/google/start")
def google_start(request: Request, response: Response, browser: BrowserClient):
    if not browser:
        raise HTTPException(403, "Start Google sign-in in the Hivelane webpage.")
    return google_browser(request, response)


@router.get("/auth/google/link")
def google_link_status(request: Request, value: AccountOwner):
    signin = request.app.state.google_signin
    return {"enabled": signin.enabled, "linked": signin.is_linked(value.account_id)}


@router.post("/auth/google/link")
def google_link(
    request: Request, response: Response, owner: SettingsOwner, data: Confirmation | None = None
):
    with owner.confirmed(data.current_password if data else None):
        pass
    return google_browser(request, response, owner.id)


@router.post("/auth/google/complete")
def google_complete(
    data: GoogleSignInCallback,
    request: Request,
    response: Response,
    browser: BrowserClient,
):
    key = request.cookies.get(GOOGLE_BROWSER_COOKIE)
    if not browser or not key:
        raise HTTPException(403, "Return to the browser where you started Google sign-in.")
    value = None
    if token := request.cookies.get(COOKIE_NAME):
        try:
            value = request.app.state.auth.authenticate(token)
        except DomainError as error:
            if error.status_code != 401:
                raise
    if value and (value.kind != "owner" or value.must_change_password):
        raise HTTPException(403, "Complete your Hivelane sign-in first.")
    result = request.app.state.google_signin.complete(
        key,
        value.account_id if value else None,
        data.state,
        data.code,
        session_token=token,
    )
    response.delete_cookie(
        GOOGLE_BROWSER_COOKIE,
        path=GOOGLE_BROWSER_PATH,
        httponly=True,
        secure=secure_cookie(request),
        samesite="strict",
    )
    if result is None:
        return {"linked": True}
    session, created = result
    session_result(request, response, session, True)
    return {
        "authenticated": True,
        **({"registered": True} if created else {}),
    }


def require_browser(browser: bool):
    if not browser:
        raise HTTPException(403, "Use the Hivelane webpage for email sign-in")


@router.get("/auth/email")
def email_enabled(request: Request):
    return {"enabled": request.app.state.email_access.signin_enabled}


@router.post("/auth/email/start")
def email_start(data: EmailStart, request: Request, browser: BrowserClient):
    require_browser(browser)
    return request.app.state.email_access.start(
        data.email, data.purpose, request.client.host if request.client else "unknown"
    )


@router.post("/auth/email/verify")
def email_verify(data: EmailVerify, request: Request, response: Response, browser: BrowserClient):
    require_browser(browser)
    result = request.app.state.email_access.verify(data.challenge_id, data.code)
    if "session" in result:
        return {"authenticated": True, **session_result(request, response, result["session"], True)}
    return result


@router.get("/auth/register/password")
def password_signup_enabled(request: Request):
    return {"enabled": request.app.state.settings.password_signup_enabled}


@router.post("/auth/register/password", status_code=201)
def password_signup(
    data: PasswordRegistration, request: Request, response: Response, browser: BrowserClient
):
    if not browser:
        raise HTTPException(403, "Create your account on the Hivelane webpage.")
    result = register_password(
        request.app.state.auth.database,
        request.app.state.settings,
        data.username,
        data.password,
        request.client.host if request.client else "unknown",
    )
    return session_result(request, response, result, True)


@router.post("/auth/register", status_code=201)
def register(data: Registration, request: Request, response: Response, browser: BrowserClient):
    require_browser(browser)
    result = request.app.state.email_access.register(
        data.registration_token, data.username, data.display_name
    )
    return session_result(request, response, result, True)


@router.get("/mcp/config")
def mcp_config(request: Request, value: AccountOwner):
    settings = request.app.state.settings
    return connection_config(
        settings.mcp_public_url,
        ask_only=settings.mcp_ask_for_help,
        events=request.app.state.mcp_events is not None,
    )


@router.post("/auth/login")
def login(data: Login, request: Request, response: Response, browser: BrowserClient):
    result = request.app.state.auth.login(data.username, data.password)
    return session_result(request, response, result, browser)


@router.get("/me")
def me(request: Request, value: Annotated[Principal, Depends(principal)], browser: BrowserClient):
    if browser and value.kind == "owner" and not value.must_change_password:
        request.app.state.source_activity.visit(value.account_id)
        me = dict(
            asdict(value), friend_invites_enabled=request.app.state.settings.friend_invites_enabled
        )
        if request.headers.get("x-hivelane-actor") == "personal":
            with request.app.state.auth.database.connect() as c:
                c.execute("BEGIN")
                return dict(
                    **me,
                    available_credits=turns.summary(c, value.account_id)["available"],
                )
        return me
    return asdict(value)


@router.get("/auth/session")
def browser_session(request: Request, response: Response, browser: BrowserClient):
    if not browser:
        raise HTTPException(403, "Use the Hivelane webpage for this browser session")
    token = request.cookies.get(COOKIE_NAME)
    if token:
        try:
            value = request.app.state.auth.authenticate(token)
            if value.kind == "owner":
                if not value.must_change_password:
                    request.app.state.source_activity.visit(value.account_id)
                return {"authenticated": True}
        except DomainError as error:
            if error.status_code != 401:
                raise
        clear_session(request, response)
    return {"authenticated": False}


@router.get("/runtime")
def runtime(request: Request, value: Actor):
    return {"delivery_enabled": request.app.state.settings.delivery_enabled}


@router.post("/auth/password")
def change_password(
    data: ChangePassword,
    request: Request,
    response: Response,
    browser: BrowserClient,
    value: Annotated[Principal, Depends(principal)],
):
    if value.kind != "owner":
        raise HTTPException(403, "This action requires an owner login")
    result = request.app.state.auth.change_password(value, data.current_password, data.new_password)
    return session_result(request, response, result, browser)


@router.post("/auth/agent-token")
def agent_token(request: Request, value: Owner):
    return request.app.state.auth.rotate_agent_token(value)


@router.delete("/auth/session", status_code=204)
def logout(
    request: Request,
    response: Response,
    browser: BrowserClient,
    value: Annotated[Principal, Depends(principal)],
    credentials: Credentials,
):
    request.app.state.auth.logout(credentials.credentials)
    if browser:
        clear_session(request, response)
