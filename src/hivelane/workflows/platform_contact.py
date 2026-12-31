import json
from uuid import NAMESPACE_URL, uuid4, uuid5

from hivelane.errors import DomainError
from hivelane.modules.matching.service import Matching, is_current_recommendation
from hivelane.modules.messaging import turn_billing
from hivelane.modules.messaging.event_routes import reserve


def _selection_request(c, actor, session_id, invocation_id, data):
    """Choose a key under the same writer lock as the order and its credit hold."""
    selection = [session_id, invocation_id, data.recipient_agent_id, data.service_id]
    key = "contact-" + str(uuid5(NAMESPACE_URL, "hivelane:contact:" + json.dumps(selection)))
    # A schema refresh can hide the legacy key between a timeout and a retry.
    # Reuse an unambiguous existing selection and validate its full original
    # brief in create_conversation. Never guess among multiple legacy orders.
    previous = c.execute(
        """SELECT t.client_request_id FROM matching_contacts m
           JOIN conversations t ON t.id=m.conversation_id
           WHERE m.session_id=? AND m.invocation_id=? AND t.recipient_id=?
             AND t.service_id=? AND t.initiator_id=?
           ORDER BY (t.client_request_id=?) DESC LIMIT 2""",
        (*selection, actor, key),
    ).fetchall()
    if data.client_request_id is None:
        if previous:
            if len(previous) > 1 and previous[0][0] != key:
                raise DomainError(
                    409, "Multiple orders for selection. Retry with the original key."
                )
            key = previous[0][0]
        return data.model_copy(update={"client_request_id": key})
    if previous and previous[0][0] == key and data.client_request_id != key:
        raise DomainError(409, "Selection already ordered. Retry without changing the key.")
    return data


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
        reply_delivery=None,
        require_credit_hold=False,
    ):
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
            data = _selection_request(c, principal.agent_id, session_id, invocation_id, data)
            result = self.contact.create_conversation(
                principal.agent_id, data, connection=c, requester_grant=requester_grant
            )
            if (
                result["duplicate"]
                and not c.execute(
                    """SELECT 1 FROM matching_contacts
                   WHERE session_id=? AND invocation_id=? AND conversation_id=?""",
                    (session_id, invocation_id, result["conversation"]["id"]),
                ).fetchone()
            ):
                raise DomainError(409, "Order belongs to another selection")
            if require_credit_hold and not result["duplicate"]:
                # A policy change between offer and acceptance must also roll back
                # the conversation, message, job and delivery in this transaction.
                turn_billing.require_initial_hold(c, result["message"]["id"])
            if reply_delivery:
                reserve(
                    c,
                    result["conversation"]["id"],
                    requester_grant.id,
                    principal.agent_id,
                    retry=result["duplicate"],
                    basic=reply_delivery == "basic",
                )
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
