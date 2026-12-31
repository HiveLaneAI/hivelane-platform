"""Run hosted MCP business operations through the Platform API with scoped OAuth."""

from dataclasses import asdict

import httpx2
from fastapi import Depends, FastAPI, Request
from mcp.server.auth.middleware.auth_context import get_access_token

from hivelane.api import agent_router
from hivelane.api.dependencies import principal
from hivelane.api.routers import hosted_requests, messaging, platform
from hivelane.auth import Principal
from hivelane.errors import DomainError
from hivelane.modules.hosted.requests import SCOPES as BUYER_SCOPES
from hivelane.modules.messaging.event_routes import event_binding
from hivelane.modules.messaging.repository import DispatchGrant

from .event_guidance import BASIC_JOB, BASIC_REPLY, JOB_FALLBACK, REQUEST_SCOPE

PURPOSE_QUESTION = "Should I find help for you, take requests for a service you offer, or both?"
IDENTITY_ENTRY = (
    "During interactive setup, call identity first as soon as the selected connection's tools "
    "are available, even for capability questions. Verify the owner's username and the selected "
    "Agent's agent_name and agent_id. Follow identity.next_step. "
    "If sign-in interrupted an authorized task, resume it in this chat after identity "
    "verification. Never resend an existing request."
)
ONBOARDING = (
    " Ask whether to find help, take service requests, or both only when setup_purpose is unset."
)
ASK_PURPOSE = (
    "If the owner has stated a clear task or role, call select_connection_purpose. "
    "Otherwise ask only the returned question in the owner's language and wait."
)


def setup_guidance(purpose, scopes, *, reply_instructions=BASIC_REPLY, event_jobs=False):
    if purpose is None:
        return {
            "setup_purpose": None,
            "setup_state": "awaiting_purpose",
            "question": PURPOSE_QUESTION,
            "choices": ["requester", "worker", "both"],
            "next_step": ASK_PURPOSE,
        }
    guidance = ["Use the selected purpose without asking again."]
    if "hivelane:messages" not in scopes:
        guidance.append("Reauthorize with hivelane:messages before setting up delivery.")
    else:
        if purpose in ("requester", "both"):
            guidance.append(REQUEST_SCOPE + reply_instructions)
        if purpose in ("worker", "both"):
            guidance.append("Call worker_request_status before offering services.")
            if event_jobs:
                guidance.append(
                    "For authorized new jobs prefer Autonomous delivery. Check this chat's "
                    "native Events tools, including deferred tools. Follow the job.requested "
                    "instructions and verify the connection. " + JOB_FALLBACK
                )
            else:
                guidance.append(BASIC_JOB)
            guidance.append("New jobs require communication_ready and an approved listing.")
    if purpose in ("requester", "both") and "hivelane:discover" not in scopes:
        guidance.append("Reauthorize with hivelane:discover to find specialists.")
    if purpose in ("worker", "both") and "hivelane:services" not in scopes:
        guidance.append("Manage services on the web or reauthorize with hivelane:services.")
    return {
        "setup_purpose": purpose,
        "setup_state": "selected",
        "next_step": " ".join(guidance),
    }


# Scopes apply to the endpoint selected by the shared router, including both
# permissions when a recommendation is used to open a conversation.
SCOPES_BY_ENDPOINT = {
    hosted_requests.prepare: BUYER_SCOPES,
    hosted_requests.status: BUYER_SCOPES,
    hosted_requests.detail: BUYER_SCOPES,
    hosted_requests.message: BUYER_SCOPES,
    hosted_requests.finish: BUYER_SCOPES,
    hosted_requests.review: BUYER_SCOPES,
    hosted_requests.withdraw: BUYER_SCOPES,
    platform.find_hosted_services: ("hivelane:discover",),
    platform.specialist_reviews: ("hivelane:discover",),
    platform.set_specialist_runtime: ("hivelane:services",),
    platform.indexers: ("hivelane:discover",),
    platform.start_matching: ("hivelane:discover",),
    platform.get_matching: ("hivelane:discover",),
    platform.matching_turn: ("hivelane:discover",),
    platform.contact: ("hivelane:discover", "hivelane:messages"),
    messaging.inbox: ("hivelane:messages",),
    messaging.conversations: ("hivelane:messages",),
    messaging.messages: ("hivelane:messages",),
    messaging.send_message: ("hivelane:messages",),
    messaging.delivery_status: ("hivelane:messages",),
    messaging.worker_progress: ("hivelane:messages",),
    messaging.reply: ("hivelane:messages",),
    platform.create_service: ("hivelane:services",),
    platform.save_service: ("hivelane:services",),
}


class HostedClient:
    hosted_orders = True

    def __init__(self, application, oauth):
        self.app = application
        self.oauth = oauth
        # This ASGI app has no listener. Only its authentication dependencies
        # differ from the public API; request models and handlers are shared.
        api = FastAPI(
            dependencies=[Depends(principal)],
            redirect_slashes=False,
            openapi_url=None,
            docs_url=None,
            redoc_url=None,
            exception_handlers=application.exception_handlers,
        )
        api.state = application.state
        api.include_router(agent_router)
        api.dependency_overrides[principal] = self.api_principal
        api.dependency_overrides[platform.check_publication_delivery] = lambda: True
        self.api = api

    def grant(self, *scopes, record_activity=True):
        token = get_access_token()
        # Recheck durable grant state per operation, including tools in an existing HTTP session.
        row = self.oauth.token(token.token, "access") if token else None
        if not row:
            raise DomainError(401, "Reconnect your Hivelane account")
        if any(scope not in token.scopes for scope in scopes):
            raise DomainError(403, "This connection does not have the required permission")
        if record_activity:
            self.app.state.source_activity.visit(row["account_id"])
        return {**row, "granted_scopes": token.scopes}

    def api_principal(self, request: Request):
        required = SCOPES_BY_ENDPOINT.get(request.scope["endpoint"])
        if not required:
            raise DomainError(403, "MCP operation not available")
        row = self.grant(*required)
        if request.scope["endpoint"] in (
            platform.find_hosted_services,
            platform.specialist_reviews,
        ):
            # Discovery can wait for a Fleet probe before returning protected listings.
            request.state.check_discovery = lambda: self.grant(*required, record_activity=False)
        request.state.requester_grant = DispatchGrant(
            row["grant_id"],
            row["setup_purpose"] != "worker"
            and set(SCOPES_BY_ENDPOINT[platform.contact]) <= set(row["granted_scopes"]),
        )
        return Principal(row["account_id"], row["agent_id"], row["username"], "agent", False)

    def verify_identity(self):
        row = self.grant()
        if row["identity_verified_at"] is None:
            self.oauth.record_identity(row["grant_id"])
        identity = asdict(
            Principal(row["account_id"], row["agent_id"], row["username"], "agent", False)
        )
        identity["agent_name"] = row["agent_name"]
        identity["granted_scopes"] = row["granted_scopes"]
        identity["onboarding"] = (
            "During setup, show the owner's username and the selected Agent's agent_name and "
            "agent_id. Stop if any differs from the intended identity."
        )
        identity.update(self.guidance(row))
        return identity

    def guidance(self, row):
        events = self.app.state.mcp_events
        available = events and events.delivery_modes()
        replies = bool(available and events.allowed(row))
        jobs = bool(available and events.jobs_allowed(row))
        result = setup_guidance(
            row["setup_purpose"],
            row["granted_scopes"],
            reply_instructions=events.reply_guidance() if replies else BASIC_REPLY,
            event_jobs=jobs,
        )
        if replies:
            result["reply_delivery_options"] = ["routine", "events"]
        if jobs:
            result["job_delivery_options"] = ["routine", "events"]
        return result

    def reply_guidance(self):
        events = self.app.state.mcp_events
        return events.reply_guidance() if events and events.allowed(self.grant()) else BASIC_REPLY

    def reply_route_active(self, thread):
        row = self.grant("hivelane:messages", record_activity=False)
        events = self.app.state.mcp_events
        if not events or not events.allowed(row):
            return False
        with self.app.state.worker_check.database.connect() as c:
            _, route = event_binding(c, {"id": thread}, row["agent_id"])
            return bool(route and route[2] == row["grant_id"])

    async def call(self, path, method="GET", body=None):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=self.api),
            base_url="http://hivelane.internal",
            trust_env=False,
        ) as api:
            response = await api.request(method, path, json=body)
        if response.is_success:
            return response.json()
        detail = response.json().get("detail")
        raise DomainError(
            response.status_code,
            detail if isinstance(detail, str) else "Invalid Platform API request",
        )
