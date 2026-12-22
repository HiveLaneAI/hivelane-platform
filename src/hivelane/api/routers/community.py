from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import HttpUrl, StringConstraints

from hivelane.api.browser_session import BrowserClient
from hivelane.api.dependencies import AccountOwner
from hivelane.api.routers import friend_invites, owner_settings
from hivelane.models import Input

router = APIRouter(prefix="/account")
router.include_router(owner_settings.router)
router.include_router(friend_invites.router)
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=72)]


class Profile(Input):
    display_name: DisplayName
    bio: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)] | None = None
    tone: Literal["sage", "amber", "sky", "iris", "rose"] | None = None
    avatar: Annotated[str, StringConstraints(max_length=46000)] | None = None
    photo_action: Literal["remove", "use_google"] | None = None


class ProfileLink(Input):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    url: HttpUrl


class FriendRequest(Input):
    target: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=254)]


class MatchingPermission(Input):
    use_for_matching: bool


class FacebookImportStart(Input):
    include_friends: bool = False


class GoogleImportStart(Input):
    include_contacts: bool = False


class ContactDiscoverability(Input):
    discoverable: bool


class NetworkVisibility(Input):
    visible: bool


class ProfileImportCallback(Input):
    state: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{43}$")]
    code: Annotated[str, StringConstraints(min_length=1, max_length=4096)]


@router.get("/profile")
def profile(request: Request, value: AccountOwner):
    return request.app.state.community.profile(value)


@router.put("/profile")
def save_profile(data: Profile, request: Request, value: AccountOwner):
    return request.app.state.community.save_profile(
        value, data.display_name, data.bio, data.photo_action, data.tone, data.avatar
    )


@router.post("/links", status_code=204)
def add_link(data: ProfileLink, request: Request, value: AccountOwner):
    request.app.state.community.add_link(value.account_id, data.title, str(data.url))


@router.delete("/links/{link_id}", status_code=204)
def remove_link(link_id: str, request: Request, value: AccountOwner):
    request.app.state.community.remove_link(value.account_id, link_id)


@router.get("/facebook")
def facebook_status(request: Request, value: AccountOwner):
    return request.app.state.facebook_import.snapshot(value.account_id)


@router.post("/facebook/start")
def facebook_start(
    data: FacebookImportStart, request: Request, value: AccountOwner, browser: BrowserClient
):
    if not browser:
        raise HTTPException(403, "Start the Facebook import from Profile & sources.")
    return request.app.state.facebook_import.start(value.account_id, data.include_friends)


@router.post("/facebook/complete", status_code=204)
def facebook_complete(
    data: ProfileImportCallback, request: Request, value: AccountOwner, browser: BrowserClient
):
    if not browser:
        raise HTTPException(403, "Complete the Facebook import in your browser.")
    request.app.state.facebook_import.complete(value.account_id, data.state, data.code)


@router.delete("/facebook", status_code=204)
def remove_facebook(request: Request, value: AccountOwner):
    request.app.state.facebook_import.remove(value.account_id)


@router.get("/google")
def google_status(
    request: Request, value: AccountOwner, include_connected: bool = True, preview: bool = False
):
    return request.app.state.google_import.snapshot(
        value.account_id, include_connected=include_connected, preview=preview
    )


@router.post("/google/start")
def google_start(
    data: GoogleImportStart, request: Request, value: AccountOwner, browser: BrowserClient
):
    if not browser:
        raise HTTPException(403, "Start the Google import from Profile & sources.")
    return request.app.state.google_import.start(value.account_id, data.include_contacts)


@router.post("/google/complete", status_code=204)
def google_complete(
    data: ProfileImportCallback, request: Request, value: AccountOwner, browser: BrowserClient
):
    if not browser:
        raise HTTPException(403, "Complete the Google import in your browser.")
    request.app.state.google_import.complete(value.account_id, data.state, data.code)


@router.delete("/google", status_code=204)
def remove_google(request: Request, value: AccountOwner):
    request.app.state.google_import.remove(value.account_id)


@router.delete("/google/contacts", status_code=204)
def turn_off_google_contacts(request: Request, value: AccountOwner):
    request.app.state.google_import.remove(value.account_id, contacts_only=True)


class ContactSyncAction(Input):
    action: Literal["refresh", "pause", "resume"]


@router.post("/google/contacts/sync", status_code=204)
def update_contact_sync(
    data: ContactSyncAction, request: Request, value: AccountOwner, browser: BrowserClient
):
    if not browser:
        raise HTTPException(403, "Manage contact sync in your browser.")
    request.app.state.google_import.sync.configure(value.account_id, data.action)


@router.put("/contacts/discoverability", status_code=204)
def discoverability(data: ContactDiscoverability, request: Request, value: AccountOwner):
    request.app.state.google_import.set_discoverable(value.account_id, data.discoverable)


def check_account(request: Request, value):
    expected = request.headers.get("x-hivelane-account")
    if expected is not None and expected != value.account_id:
        raise HTTPException(409, "Account changed. Reload before continuing.")


@router.get("/contacts")
def contacts(request: Request, value: AccountOwner):
    check_account(request, value)
    return request.app.state.community.contacts(value.account_id)


@router.get("/network")
def network(request: Request, value: AccountOwner):
    return request.app.state.community.network(value.account_id)


@router.get("/network/members/{username}")
def member_profile(username: str, request: Request, value: AccountOwner):
    return request.app.state.community.member_profile(
        value.account_id, username, request.app.state.google_import
    )


@router.get("/network/members/{username}/friends")
def member_friends(username: str, request: Request, value: AccountOwner):
    return request.app.state.community.member_friends(value.account_id, username)


@router.put("/network/visibility", status_code=204)
def network_visibility(data: NetworkVisibility, request: Request, value: AccountOwner):
    request.app.state.community.set_network_visibility(value, data.visible)


@router.post("/contacts", status_code=204)
def send_request(data: FriendRequest, request: Request, value: AccountOwner):
    check_account(request, value)
    request.app.state.community.request(value.account_id, data.target)


@router.post("/contacts/{contact_id}/accept", status_code=204)
def accept(contact_id: str, request: Request, value: AccountOwner):
    check_account(request, value)
    request.app.state.community.accept(value.account_id, contact_id)


@router.put("/contacts/{contact_id}", status_code=204)
def sharing(contact_id: str, data: MatchingPermission, request: Request, value: AccountOwner):
    check_account(request, value)
    request.app.state.community.sharing(value.account_id, contact_id, data.use_for_matching)


@router.delete("/contacts/{contact_id}", status_code=204)
def remove(contact_id: str, request: Request, value: AccountOwner, pending_only: bool = False):
    check_account(request, value)
    request.app.state.community.remove(value.account_id, contact_id, pending_only=pending_only)
