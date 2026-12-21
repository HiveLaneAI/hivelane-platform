import re
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from hivelane.api.browser_session import COOKIE_NAME, browser_client
from hivelane.auth import Principal
from hivelane.modules.identity.web_actor import web_actor

bearer = HTTPBearer(auto_error=False)
BearerCredentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def authentication_credentials(request: Request, supplied: BearerCredentials):
    if "authorization" in request.headers:
        if supplied is not None and supplied.scheme.lower() == "bearer":
            return supplied
    elif browser_client(request) and (token := request.cookies.get(COOKIE_NAME)):
        return HTTPAuthorizationCredentials(scheme="session", credentials=token)
    raise HTTPException(
        401, "A Bearer token or browser session is required", headers={"WWW-Authenticate": "Bearer"}
    )


Credentials = Annotated[HTTPAuthorizationCredentials, Depends(authentication_credentials)]


def principal(request: Request, credentials: Credentials) -> Principal:
    value = request.app.state.auth.authenticate(credentials.credentials)
    if credentials.scheme == "session" and value.kind != "owner":
        raise HTTPException(401, "An owner login is required for a browser session")
    request.state.owner_session = credentials.scheme == "session" and value.kind == "owner"
    if (identifier := request.headers.get("x-hivelane-actor")) is not None:
        if credentials.scheme != "session":
            raise HTTPException(403, "Actor selection requires an owner browser session")
        path = request.url.path.removeprefix(request.scope.get("root_path", "")).rstrip("/")
        if identifier == "personal":
            if path == "/api/me" and value.must_change_password:
                return value
            if (
                not re.fullmatch(r"/api/v1/services/[^/]+/reviews?", path)
                and path
                not in {
                    "/api/me",
                    "/api/search",
                    "/api/agents",
                    "/api/v1/evaluations",
                    "/api/requests",
                    "/api/conversations",
                    "/api/v1/matching/sessions",
                }
                and not path.startswith(
                    (
                        "/api/requests/",
                        "/api/recommendations/",
                        "/api/conversations/",
                        "/api/v1/matching/sessions/",
                        "/api/v1/conversations/",
                    )
                )
            ):
                raise HTTPException(403, "Personal identity only supports requests and messages")
        parts = path.split("/")
        archive = (
            request.method == "GET"
            and parts[:3] == ["", "api", "conversations"]
            and (
                (len(parts) == 5 and parts[4] in ("deliveries", "messages"))
                or (len(parts) == 6 and parts[4] == "attachments")
            )
        )
        value = web_actor(request.app.state.auth.database, value, identifier, archive=archive)
    if value.kind == "agent" and request.headers.get("x-hivelane-client") == "mcp":
        request.app.state.source_activity.visit(value.account_id)
    return value


def signed_in(value: Annotated[Principal, Depends(principal)]) -> Principal:
    if value.must_change_password:
        raise HTTPException(403, "Change your initial password first")
    return value


def actor(value: Annotated[Principal, Depends(signed_in)]) -> Principal:
    if not value.agent_id:
        raise HTTPException(409, "Select an agent to use this operation")
    return value


def account_owner(value: Annotated[Principal, Depends(signed_in)]) -> Principal:
    if value.kind != "owner":
        raise HTTPException(403, "This action requires an owner login")
    return value


SignedIn = Annotated[Principal, Depends(signed_in)]
AccountOwner = Annotated[Principal, Depends(account_owner)]


def owner(value: Annotated[Principal, Depends(actor)]) -> Principal:
    if value.kind != "owner":
        raise HTTPException(403, "This action requires an owner login")
    return value


Actor = Annotated[Principal, Depends(actor)]
Owner = Annotated[Principal, Depends(owner)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
After = Annotated[int, Query(ge=0)]
