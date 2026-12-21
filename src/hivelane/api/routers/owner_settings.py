"""Account settings belong to the signed-in human, never an OAuth agent grant."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import StringConstraints

from hivelane.api.browser_session import clear_session, session_result
from hivelane.api.dependencies import AccountOwner, Credentials
from hivelane.models import Input, Password, Username
from hivelane.modules.identity.settings import OwnerSettings

router = APIRouter()


def browser_owner(request: Request, value: AccountOwner, credentials: Credentials):
    if credentials.scheme != "session":
        raise HTTPException(403, "Use your own browser session to manage account settings.")
    return OwnerSettings(
        request.app.state.auth.database,
        value,
        credentials.credentials,
        request.app.state.settings.admin_users,
        request.app.state.settings.billing.environment,
    )


SettingsOwner = Annotated[OwnerSettings, Depends(browser_owner)]
Audience = Literal["private", "friends", "extended", "members"]
SignupUsername = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_]{2,23}$")]


class Privacy(Input):
    discoverable: bool | None = None
    network_visible: bool | None = None
    profile_audience: Audience | None = None
    friends_audience: Audience | None = None


class Confirmation(Input):
    current_password: Annotated[str, StringConstraints(max_length=256)] | None = None


class Rename(Confirmation):
    username: SignupUsername


class SetPassword(Confirmation):
    new_password: Password


class EmailChange(Confirmation):
    email: Annotated[str, StringConstraints(max_length=254)]


class EmailVerify(Input):
    challenge_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{32}$")]
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]


class Close(Confirmation):
    username: Username


class Revoke(Input):
    id: Annotated[str, StringConstraints(min_length=1, max_length=64)]


@router.get("/settings")
def account_settings(request: Request, owner: SettingsOwner):
    account = owner.snapshot()
    return {
        **account,
        "email_verified": bool(account["email"]),
        "email_signin_enabled": request.app.state.email_access.signin_enabled,
        "google_enabled": request.app.state.google_signin.enabled,
        "email_enabled": request.app.state.email_access.enabled,
    }


@router.put("/privacy", status_code=204)
def privacy(data: Privacy, owner: SettingsOwner):
    owner.privacy(data)


@router.post("/sessions/revoke", status_code=204)
def revoke(data: Revoke, owner: SettingsOwner):
    owner.revoke(data.id)


@router.post("/username", status_code=204)
def username(data: Rename, owner: SettingsOwner):
    owner.rename(data)


@router.post("/password", status_code=204)
def password(data: SetPassword, owner: SettingsOwner, request: Request, response: Response):
    session_result(request, response, owner.change_password(data), True)


@router.post("/google/unlink", status_code=204)
def unlink(data: Confirmation, owner: SettingsOwner):
    owner.unlink_google(data.current_password)


@router.post("/email/start")
def email_start(data: EmailChange, owner: SettingsOwner, request: Request):
    with owner.confirmed(data.current_password) as (_, account):
        if account["email"] == data.email.strip().lower():
            raise HTTPException(409, "This address is already verified for your account.")
    return request.app.state.email_access.start(
        data.email, owner.challenge, request.client.host if request.client else "unknown"
    )


@router.post("/email/verify", status_code=204)
def email_verify(data: EmailVerify, owner: SettingsOwner, request: Request):
    request.app.state.email_access.verify(data.challenge_id, data.code, settings_owner=owner)


@router.post("/email/remove", status_code=204)
def email_remove(data: Confirmation, owner: SettingsOwner, request: Request):
    owner.remove_email(
        data.current_password, google_enabled=request.app.state.google_signin.enabled
    )


@router.post("/delete", status_code=204)
def close(data: Close, owner: SettingsOwner, request: Request, response: Response):
    owner.close(data, request.app.state.google_import.sync, request.app.state.endpoints)
    clear_session(request, response)
