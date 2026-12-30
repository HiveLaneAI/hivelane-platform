import json
from uuid import NAMESPACE_URL, uuid4, uuid5

from hivelane.errors import DomainError
from hivelane.modules.matching.service import Matching, is_current_recommendation
from hivelane.modules.messaging.event_routes import reserve


class PlatformContact:
    def __init__(self, database, matching, contact):
        self.database = database
        self.matching = matching
        self.contact = contact

    def create(
        self,
        principal,
        session_id,
        invocation_id,
        data,
        *,
        requester_grant=None,
        event_replies=False,
    ):
        if data.client_request_id is None:
            # One order per selection across transports and grants. Keep mutable
            # content out of the key so changing the brief conflicts on retry.
            selection = json.dumps(
                [session_id, invocation_id, data.recipient_agent_id, data.service_id]
            )
            key = "contact-" + str(uuid5(NAMESPACE_URL, "hivelane:contact:" + selection))
            data = data.model_copy(update={"client_request_id": key})
        # The snapshot check also suppresses results after data revocation.
        current = self.matching.get(principal, session_id)
        invocation = next(
            (row for row in current["invocations"] if row["id"] == invocation_id), None
        )
        if not invocation or invocation["status"] != "completed" or not invocation["result"]:
            raise DomainError(409, "A current completed recommendation is required")
        if (data.recipient_agent_id, data.service_id) not in {
            (item["agent_id"], item["service_id"]) for item in invocation["result"]["candidates"]
        }:
            raise DomainError(400, "Choose a candidate and its service from this recommendation")
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            session = Matching.owned(c, principal.agent_id, session_id)
            version = c.execute(
                "SELECT v.state,e.status FROM indexer_versions v JOIN indexer_engines e "
                "ON e.id=v.engine_id WHERE v.engine_id=? AND v.version=?",
                (session["engine_id"], session["version"]),
            ).fetchone()
            if not version or version["state"] != "published" or version["status"] != "active":
                raise DomainError(409, "Indexer unavailable")
            saved = c.execute(
                "SELECT * FROM matching_invocations WHERE id=? AND session_id=?",
                (invocation_id, session_id),
            ).fetchone()
            # A writer lock prevents concurrent source/grant/catalog changes during this check.
            view = self.matching.data.view(
                principal.account_id, principal.agent_id, session["engine_id"]
            )
            if not is_current_recommendation(saved["view_fingerprint"], view, invocation["result"]):
                raise DomainError(409, "Authorized data changed; request a new recommendation")
            result = self.contact.create_conversation(
                principal.agent_id, data, connection=c, requester_grant=requester_grant
            )
            if event_replies:
                reserve(
                    c,
                    result["conversation"]["id"],
                    requester_grant.id,
                    principal.agent_id,
                    retry=result["duplicate"],
                )
            old = c.execute(
                "SELECT invocation_id FROM matching_contacts WHERE session_id=? AND "
                "conversation_id=?",
                (session_id, result["conversation"]["id"]),
            ).fetchone()
            if old and old["invocation_id"] != invocation_id:
                raise DomainError(409, "Conversation already linked to another invocation")
            c.execute(
                "INSERT OR IGNORE INTO matching_contacts VALUES (?,?,?,?,?)",
                (
                    str(uuid4()),
                    session_id,
                    invocation_id,
                    data.recipient_agent_id,
                    result["conversation"]["id"],
                ),
            )
        return result
