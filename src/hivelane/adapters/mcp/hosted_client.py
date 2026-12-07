"""Dispatch MCP operations to the same domain services with a request-local principal."""

from dataclasses import asdict
from urllib.parse import parse_qs, unquote, urlsplit

from mcp.server.auth.middleware.auth_context import get_access_token

from hivelane.auth import Principal
from hivelane.contracts.data_v1 import ServiceOffering
from hivelane.contracts.indexer_v1 import MatchStart, MatchTurn
from hivelane.errors import DomainError
from hivelane.models import BotReply, NewConversation, NewMessage

PURPOSE_QUESTION = "Should I find help for you, take requests for a service you offer, or both?"
IDENTITY_ENTRY = (
    "During interactive setup, call identity first as soon as the selected connection's tools "
    "are available, even for capability questions. Verify username and agent_id."
)
ONBOARDING = (
    IDENTITY_ENTRY + " Follow identity.next_step to confirm whether the owner wants to find help, "
    "take service requests, or both."
)
ASK_PURPOSE = (
    "If the owner has stated a clear task or role, call select_connection_purpose. "
    "Otherwise ask only the returned question in the owner's language and wait."
)


def setup_guidance(purpose):
    if purpose is None:
        return {
            "setup_purpose": None,
            "setup_state": "awaiting_purpose",
            "question": PURPOSE_QUESTION,
            "choices": ["requester", "worker", "both"],
            "next_step": ASK_PURPOSE,
        }
    steps = {
        "requester": "Call reply_notification_status for the reply Routine.",
        "worker": "Call worker_request_status for the Incoming requests Routine.",
        "both": (
            "Call reply_notification_status and worker_request_status separately. Set up two "
            "distinct Routines with their own URL and key."
        ),
    }
    return {
        "setup_purpose": purpose,
        "setup_state": "selected",
        "next_step": f"{steps[purpose]} Report a role ready only when communication_ready is true.",
    }


class HostedClient:
    def __init__(self, application, oauth):
        self.app = application
        self.oauth = oauth

    def grant(self, scope=None):
        token = get_access_token()
        # Recheck durable grant state per operation, including tools in an existing HTTP session.
        row = self.oauth.token(token.token, "access") if token else None
        if not row:
            raise DomainError(401, "Reconnect your Hivelane account")
        if scope and scope not in token.scopes:
            raise DomainError(403, "This connection does not have the required permission")
        self.app.state.google_import.sync.visit(row["account_id"])
        return row

    def principal(self, scope=None):
        row = self.grant(scope)
        return Principal(row["account_id"], row["agent_id"], row["username"], "agent", False)

    def verify_identity(self):
        row = self.grant()
        if row["identity_verified_at"] is None:
            self.oauth.record_identity(row["grant_id"])
        identity = asdict(
            Principal(row["account_id"], row["agent_id"], row["username"], "agent", False)
        )
        identity["granted_scopes"] = get_access_token().scopes
        identity["onboarding"] = (
            "Verify username and agent_id. Stop if either differs from the intended identity."
        )
        identity.update(setup_guidance(row["setup_purpose"]))
        return identity

    def call(self, path, method="GET", body=None):
        parts = urlsplit(path)
        route = parts.path
        segments = [unquote(segment) for segment in route.split("/") if segment]
        query = parse_qs(parts.query)
        after = max(0, int(query.get("after", [0])[0]))
        state = self.app.state
        if route == "/api/me":
            return self.verify_identity()
        scope = (
            "hivelane:discover"
            if route.startswith("/api/v1/matching/") or route == "/api/v1/indexers"
            else "hivelane:services"
            if segments[:3] == ["api", "v1", "services"]
            else "hivelane:messages"
        )
        actor = self.principal(scope)
        if route == "/api/v1/indexers" and method == "GET":
            return {"indexers": state.indexers.list(None)}
        if route == "/api/v1/matching/sessions" and method == "POST":
            return state.platform_matching.start(actor, MatchStart.model_validate(body))
        if segments[:4] == ["api", "v1", "matching", "sessions"] and len(segments) in (5, 6):
            identifier = segments[4]
            if len(segments) == 5 and method == "GET":
                return state.platform_matching.get(actor, identifier)
            if len(segments) == 6 and segments[5] == "turns" and method == "POST":
                data = MatchTurn.model_validate(body)
                if data.client_key == "initial":
                    raise DomainError(400, "The initial key is reserved")
                return state.platform_matching.invoke(actor, identifier, data.client_key, data.text)
            if len(segments) == 6 and segments[5] == "contacts" and method == "POST":
                # Contact requires both matching and messaging consent.
                self.principal("hivelane:messages")
                return state.platform_contact.create(
                    actor,
                    identifier,
                    body["invocation_id"],
                    NewConversation.model_validate(body["conversation"]),
                )
        if route == "/api/agent/inbox" and method == "GET":
            return state.messaging.inbox(actor.agent_id, after, 100)
        if route == "/api/conversations" and method == "GET":
            offset = max(0, int(query.get("offset", [0])[0]))
            return {"conversations": state.messaging.conversations(actor.agent_id, 100, offset)}
        if (
            segments[:2] == ["api", "conversations"]
            and len(segments) == 4
            and segments[3] == "messages"
        ):
            identifier = segments[2]
            if method == "GET":
                rows = state.messaging.messages(actor.agent_id, identifier, after, 100)
                return {"messages": rows, "next_after": rows[-1]["id"] if rows else after}
            if method == "POST":
                return state.messaging.send_message(
                    actor.agent_id, identifier, NewMessage.model_validate(body)
                )
        if route == "/api/agent/replies" and method == "POST":
            data = BotReply.model_validate(body)
            message = state.messaging.reply(actor.agent_id, data.request_id, data.result)
            return {"received": True, "duplicate": message["duplicate"], "message": message}
        if segments[:3] == ["api", "v1", "services"] and (method, len(segments)) in {
            ("POST", 3),
            ("PUT", 4),
        }:
            return state.catalog.save_service(
                actor.agent_id,
                ServiceOffering.model_validate(body),
                segments[3] if method == "PUT" else None,
                publication_check=state.worker_check.require_publication,
            )
        raise DomainError(404, "MCP operation not available")
