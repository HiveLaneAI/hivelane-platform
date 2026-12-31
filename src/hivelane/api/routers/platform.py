from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response

from hivelane.adapters.github_contributions import ContributionImport
from hivelane.api.browser_session import COOKIE_NAME, BrowserClient, session_result
from hivelane.api.dependencies import (
    AccountOwner,
    Actor,
    Credentials,
    Limit,
    Offset,
    Owner,
    SignedIn,
)
from hivelane.api.routers.owner_settings import SettingsOwner
from hivelane.contracts.data_v1 import (
    AgentCreate,
    DataGrant,
    Evaluation,
    ServiceOffering,
    SourceConnection,
    SyncBatch,
)
from hivelane.contracts.indexer_v1 import EngineCreate, EngineVersion, MatchStart, MatchTurn
from hivelane.errors import DomainError
from hivelane.models import (
    ClientID,
    Input,
    NewConversation,
    Review,
    ReviewSort,
    Runtime,
    ShortText,
    Username,
)
from hivelane.modules.catalog import specialists
from hivelane.modules.hosted import discovery, reviews

router = APIRouter(prefix="/v1")
agent_router = APIRouter(prefix="/v1")


class SelectAgent(Input):
    agent_id: ShortText


class Organization(Input):
    name: ShortText


class Member(Input):
    username: Username


class Availability(Input):
    status: Literal["active", "paused"]


class VersionState(Input):
    state: Literal["published", "withdrawn"]


class MatchedConversation(NewConversation):
    client_request_id: ClientID | None = None


class Contact(Input):
    invocation_id: ShortText
    conversation: MatchedConversation
    reply_delivery: Literal["basic", "events"] | None = None


@router.get("/identity/agents")
def owned_agents(request: Request, value: AccountOwner):
    agents = request.app.state.catalog.owned_agents(value.account_id)
    request.app.state.worker_check.describe_agents(value.account_id, agents)
    return {"agents": agents}


class Intake(Input):
    paused: bool


@router.put("/identity/availability")
def pause_intake(data: Intake, request: Request, value: Owner):
    return request.app.state.catalog.pause(value.agent_id, data.paused)


@router.delete("/services/{service_id}")
def delete_service(service_id: str, request: Request, value: Owner):
    return request.app.state.catalog.delete_service(value.agent_id, service_id)


@router.post("/identity/agents")
def create_agent(data: AgentCreate, request: Request, value: AccountOwner):
    return request.app.state.catalog.create_agent(value.account_id, data)


@router.post("/identity/active-agent")
def select_agent(
    data: SelectAgent,
    request: Request,
    response: Response,
    browser: BrowserClient,
    value: AccountOwner,
):
    result = request.app.state.auth.select_agent(value, data.agent_id)
    return session_result(request, response, result, browser, authenticated=False)


@router.get("/identity/organizations")
def organizations(request: Request, value: AccountOwner):
    return {"organizations": request.app.state.auth.organizations(value.account_id)}


@router.post("/identity/organizations")
def organization(data: Organization, request: Request, value: AccountOwner):
    return request.app.state.auth.create_organization(value.account_id, data.name)


@router.post("/identity/organizations/{organization_id}/members")
def member(organization_id: str, data: Member, request: Request, value: AccountOwner):
    return request.app.state.auth.add_member(value.account_id, organization_id, data.username)


@router.get("/directory/services")
def directory_services(request: Request, response: Response):
    """The same published listings for every viewer, independent of credentials."""
    response.headers["Cache-Control"] = "no-store"
    return {"services": request.app.state.catalog.directory()}


@router.get("/directory/services/{service_id}/reviews")
def public_reviews(
    service_id: str,
    request: Request,
    response: Response,
    limit: Limit = 20,
    offset: Offset = 0,
    sort: ReviewSort = "newest",
):
    response.headers["Cache-Control"] = "no-store"
    return specialists.reviews(
        request.app.state.catalog.database, service_id, limit, offset, sort=sort
    )


def _review_account(request, account):
    expected = request.headers.get("x-hivelane-account")
    if (expected or request.method != "GET") and expected != account:
        raise DomainError(409, "Account changed. Reload before continuing.")


def _recheck_session(request):
    # A concurrent sign-out can revoke this session during a Fleet check.
    if getattr(request.state, "owner_session", False):
        request.app.state.auth.authenticate(request.cookies[COOKIE_NAME])
    elif check := getattr(request.state, "check_discovery", None):
        check()


@agent_router.get("/services/{service_id}/reviews")
def specialist_reviews(
    service_id: str,
    request: Request,
    response: Response,
    value: SignedIn,
    limit: Limit = 20,
    offset: Offset = 0,
    sort: ReviewSort = "newest",
):
    response.headers["Cache-Control"] = "no-store"
    _review_account(request, value.account_id)
    # Existing Agent IDs and hosted directory IDs are both plain UUIDs. Preserve
    # ordinary listings first, and honor the explicit hosted- prefix on Web cards.
    if not service_id.startswith("hosted-"):
        try:
            return specialists.reviews(
                request.app.state.catalog.database,
                service_id,
                limit,
                offset,
                sort=sort,
                viewer=value.account_id,
                owner=getattr(request.state, "owner_session", False),
            )
        except DomainError as exc:
            if exc.status_code != 404:
                raise
    result = reviews.read(
        request.app.state.hosted,
        service_id.removeprefix("hosted-"),
        limit,
        offset,
        sort,
        viewer=value.account_id,
    )
    _recheck_session(request)
    return result


@router.put("/services/{service_id}/review")
def rate_specialist(service_id: str, data: Review, request: Request, owner: SettingsOwner):
    _review_account(request, owner.id)
    return specialists.change_review(owner, service_id, data)


@router.delete("/services/{service_id}/review")
def remove_review(service_id: str, request: Request, owner: SettingsOwner):
    _review_account(request, owner.id)
    return specialists.change_review(owner, service_id, None)


@agent_router.put("/identity/runtime")
def set_specialist_runtime(data: Runtime, request: Request, value: Actor):
    return specialists.set_runtime(request.app.state.catalog.database, value.agent_id, data)


@agent_router.get("/hosted/search")
def find_hosted_services(
    request: Request,
    response: Response,
    value: SignedIn,
    query: ShortText | None = None,
    service_link: str | None = None,
    service_id: str | None = None,
):
    """Use the authenticated account for both browser and scoped MCP discovery."""
    _review_account(request, value.account_id)
    response.headers["Cache-Control"] = "no-store"
    result = discovery.search(
        request.app.state.hosted,
        value.account_id,
        query=query,
        service_link=service_link,
        service_id=service_id,
    )
    _recheck_session(request)
    return result


@router.get("/services")
def services(request: Request, value: SignedIn):
    return {"services": request.app.state.catalog.services(owner_id=value.account_id)}


def check_publication_delivery(credentials: Credentials, verify_delivery: bool = False):
    return credentials.scheme == "session" or verify_delivery


CheckDelivery = Annotated[bool, Depends(check_publication_delivery)]


@agent_router.post("/services")
def create_service(data: ServiceOffering, request: Request, value: Actor, verify: CheckDelivery):
    check = request.app.state.worker_check.require_publication if verify else None
    return request.app.state.catalog.save_service(value.agent_id, data, publication_check=check)


@agent_router.put("/services/{service_id}")
def save_service(
    service_id: str, data: ServiceOffering, request: Request, value: Actor, verify: CheckDelivery
):
    check = request.app.state.worker_check.require_publication if verify else None
    return request.app.state.catalog.save_service(
        value.agent_id, data, service_id, publication_check=check
    )


class SyncPreference(Input):
    enabled: bool


@router.get("/connector-settings")
def connector_settings(request: Request, value: AccountOwner):
    return {"connectors": request.app.state.source_activity.settings(value.account_id)}


@router.put("/connector-settings/{provider}", status_code=204)
def set_connector_sync(provider: str, data: SyncPreference, request: Request, value: AccountOwner):
    request.app.state.source_activity.configure(value.account_id, provider, data.enabled)


@router.get("/sources")
def sources(request: Request, value: AccountOwner):
    return {"connections": request.app.state.evidence.connections(value.account_id)}


@router.post("/sources")
def source(data: SourceConnection, request: Request, value: AccountOwner):
    return request.app.state.evidence.create(value.account_id, data)


@router.post("/sources/{connection_id}/sync")
def source_sync(connection_id: str, data: SyncBatch, request: Request, value: AccountOwner):
    return request.app.state.evidence.sync(value.account_id, connection_id, data)


@router.post("/sources/{connection_id}/github-contributions")
def github_contributions(
    connection_id: str, data: ContributionImport, request: Request, value: AccountOwner
):
    return request.app.state.evidence.sync_github(value.account_id, connection_id, data)


@router.delete("/sources/{connection_id}")
def source_revoke(connection_id: str, request: Request, value: AccountOwner):
    return request.app.state.evidence.revoke(value.account_id, connection_id)


@router.get("/grants")
def grants(request: Request, value: AccountOwner):
    return {"grants": request.app.state.data.grants(value.account_id)}


@router.post("/grants")
def grant(data: DataGrant, request: Request, value: AccountOwner):
    return request.app.state.data.grant(value.account_id, data)


@router.delete("/grants/{grant_id}")
def revoke_grant(grant_id: str, request: Request, value: AccountOwner):
    return request.app.state.data.revoke(value.account_id, grant_id)


@router.get("/data/views/{engine_id}")
def data_view(engine_id: str, request: Request, value: Actor):
    return request.app.state.data.view(value.account_id, value.agent_id, engine_id)


@agent_router.get("/indexers")
def indexers(request: Request, value: SignedIn):
    return {
        "indexers": request.app.state.indexers.list(
            value.account_id if value.kind == "owner" else None
        )
    }


@router.post("/indexers")
def create_indexer(data: EngineCreate, request: Request, value: AccountOwner):
    return request.app.state.indexers.create(value.account_id, data)


@router.post("/indexers/{engine_id}/versions")
def add_version(engine_id: str, data: EngineVersion, request: Request, value: AccountOwner):
    return request.app.state.indexers.add_version(value.account_id, engine_id, data)


@router.post("/indexers/{engine_id}/versions/{version}/test")
def test_version(engine_id: str, version: str, request: Request, value: AccountOwner):
    return request.app.state.indexers.test(value.account_id, engine_id, version)


@router.put("/indexers/{engine_id}/versions/{version}")
def version_state(
    engine_id: str, version: str, data: VersionState, request: Request, value: AccountOwner
):
    return request.app.state.indexers.version_state(
        value.account_id, engine_id, version, data.state
    )


@router.put("/indexers/{engine_id}/availability")
def engine_availability(engine_id: str, data: Availability, request: Request, value: AccountOwner):
    return request.app.state.indexers.availability(value.account_id, engine_id, data.status)


@router.get("/indexers/{engine_id}/diagnostics")
def engine_diagnostics(engine_id: str, request: Request, value: AccountOwner):
    return {"invocations": request.app.state.indexers.diagnostics(value.account_id, engine_id)}


@agent_router.post("/matching/sessions")
def start_matching(data: MatchStart, request: Request, value: Actor):
    return request.app.state.platform_matching.start(value, data)


@agent_router.get("/matching/sessions/{session_id}")
def get_matching(session_id: str, request: Request, value: Actor):
    return request.app.state.platform_matching.get(value, session_id)


@agent_router.post("/matching/sessions/{session_id}/turns")
def matching_turn(session_id: str, data: MatchTurn, request: Request, value: Actor):
    from hivelane.errors import DomainError

    if data.client_key == "initial":
        raise DomainError(400, "The initial key is reserved")
    return request.app.state.platform_matching.invoke(value, session_id, data.client_key, data.text)


@agent_router.post("/matching/sessions/{session_id}/contacts")
def contact(session_id: str, data: Contact, request: Request, value: Actor):
    grant = getattr(request.state, "requester_grant", None)
    if data.reply_delivery and (not grant or not grant.can_dispatch):
        raise DomainError(403, "Reply reservations require a hosted MCP requester connection")
    if data.reply_delivery == "events" and not request.app.state.mcp_events:
        raise DomainError(403, "Event subscriptions require an enabled hosted MCP connection")
    return request.app.state.platform_contact.create(
        value,
        session_id,
        data.invocation_id,
        data.conversation,
        requester_grant=grant,
        reply_delivery=data.reply_delivery,
        require_credit_hold=grant is not None and request.app.state.settings.mcp_ask_for_help,
    )


@router.post("/evaluations")
def evaluate(data: Evaluation, request: Request, value: Actor):
    return request.app.state.evaluation.record(value, data)


@router.get("/evaluations")
def evaluations(request: Request, value: SignedIn):
    return {"evaluations": request.app.state.evaluation.list(value)}


@router.get("/conversations/{conversation_id}/observations")
def observations(conversation_id: str, request: Request, value: Actor):
    return request.app.state.evaluation.observations(value, conversation_id)
