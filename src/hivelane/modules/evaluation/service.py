import json
import time
from uuid import uuid4

from hivelane.errors import DomainError


class EvaluationService:
    def __init__(self, database):
        self.database = database

    def record(self, principal, data):
        with self.database.connect() as c:
            if data.kind == "routing":
                allowed = c.execute(
                    "SELECT 1 FROM matching_sessions WHERE id=? AND agent_id=?",
                    (data.subject_id, principal.agent_id),
                ).fetchone()
            elif data.kind == "service":
                allowed = c.execute(
                    "SELECT 1 FROM conversations WHERE id=? AND (initiator_id=? OR recipient_id=?)",
                    (data.subject_id, principal.agent_id, principal.agent_id),
                ).fetchone()
            else:
                allowed = c.execute(
                    "SELECT 1 FROM indexer_engines WHERE id=? AND provider_account_id=?",
                    (data.subject_id, principal.account_id),
                ).fetchone()
            if not allowed:
                raise DomainError(404, "Evaluation subject not found")
            identifier = str(uuid4())
            c.execute(
                "INSERT INTO evaluations VALUES (?,?,?,?,?,?,?)",
                (
                    identifier,
                    principal.account_id,
                    principal.agent_id,
                    data.kind,
                    data.subject_id,
                    json.dumps(data.value),
                    time.time(),
                ),
            )
        return {
            "id": identifier,
            "recorded": True,
            "basis": "caller feedback; not an independently verified score",
        }

    def list(self, principal):
        with self.database.connect() as c:
            return [
                dict(row) | {"value": json.loads(row["value"])}
                for row in c.execute(
                    "SELECT * FROM evaluations WHERE account_id=? ORDER BY created_at "
                    "DESC LIMIT 100",
                    (principal.account_id,),
                )
            ]

    def observations(self, principal, conversation_id):
        from hivelane.modules.messaging.service import Messaging

        with self.database.connect() as c:
            conversation = Messaging.conversation_for(c, conversation_id, principal.agent_id)
            rows = [
                dict(row)
                for row in c.execute(
                    "SELECT m.id,m.created_at,m.in_reply_to_message_id,m.requires_respons"
                    "e,m.sender_id FROM messages m WHERE conversation_id=? ORDER BY id",
                    (conversation_id,),
                )
            ]
            linked = c.execute(
                "SELECT s.constraints_json FROM matching_contacts mc JOIN "
                "matching_sessions s ON s.id=mc.session_id WHERE mc.conversation_id=?",
                (conversation_id,),
            ).fetchone()
        deadline = (
            json.loads(linked["constraints_json"]).get("response_seconds") if linked else None
        )
        first_reply = next(
            (m for m in rows if m["sender_id"] != conversation["initiator_id"]), None
        )
        elapsed = (first_reply["created_at"] if first_reply else time.time()) - conversation[
            "created_at"
        ]
        return {
            "messages": rows,
            "response_deadline_seconds": deadline,
            "first_reply_seconds": elapsed if first_reply else None,
            "deadline_missed": bool(deadline and elapsed > deadline),
            "effective_reply": "requires participant judgment",
            "next_action": "Requester decides whether to contact an alternative",
            "observed_at": time.time(),
        }
