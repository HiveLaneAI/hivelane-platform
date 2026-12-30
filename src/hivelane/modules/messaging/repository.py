import time
from dataclasses import dataclass
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.models import NewMessage
from hivelane.modules.catalog.access import can_request, has_dispatch_capacity
from hivelane.modules.commerce import turns
from hivelane.modules.messaging import reply_tokens, turn_billing
from hivelane.modules.messaging.event_routes import (
    event_binding,
    job_binding,
    job_check_key,
    job_state,
    live_worker,
    worker_route,
)

CONNECTION_CHECK_AGENT_ID = "hivelane-connection-check"
REPLY_TIMEOUT_SECONDS = 300

# The list and its live notifications must observe the same visibility rules.
VISIBLE_THREADS = """
    WITH actors(id) AS (
      SELECT :actor WHERE :owner IS NULL UNION ALL
      SELECT id FROM agents WHERE account_id=:owner
    ), threads AS (
      SELECT c.*,CASE WHEN initiator_id IN actors THEN initiator_id
                      ELSE recipient_id END AS acting_agent_id
      FROM conversations c
      WHERE (initiator_id IN actors OR recipient_id IN actors) AND initiator_id!=:check
    ), visible AS (
      SELECT c.*,j.state AS job_status FROM threads c
      LEFT JOIN service_jobs j ON j.conversation_id=c.id
      WHERE :review OR c.initiator_id=c.acting_agent_id OR j.state IS NULL
          OR j.state NOT IN ('pending','declined')
    )
"""


@dataclass(frozen=True)
class DispatchGrant:
    id: str
    can_dispatch: bool


def delivery_binding(
    connection, routes, conversation, recipient, requester_grant=None, *, requires_response=True
):
    check = conversation["initiator_id"] == CONNECTION_CHECK_AGENT_ID
    reply = recipient == conversation["initiator_id"] or (
        check and conversation["client_request_id"].startswith("reply.")
    )
    if reply and not check:
        reserved, binding = event_binding(connection, conversation, recipient)
        if reserved:
            return binding
    if not reply and not requires_response:
        # A requester's FYI is visible in history but cannot wake a Worker for free.
        return None
    jobs = None if reply else worker_route(connection, recipient)
    route = routes.get(f"reply:{recipient}" if reply else recipient)
    if jobs:
        if not live_worker(connection, jobs):
            return None
        if check:
            prefix = conversation["client_request_id"].split(":", 1)[0]
            return job_binding(jobs) if prefix == job_check_key(jobs) else None
        if job_state(connection, jobs, time.time()) != "verified":
            return None
    elif not route:
        return None
    elif check:
        expected = conversation["client_request_id"].split(":", 1)[0].removeprefix("reply.")
        return (route.key, route.revision, None) if expected == route.check_revision else None
    if not connection.execute(
        "SELECT 1 FROM agents WHERE id=? AND active=1", (recipient,)
    ).fetchone():
        return None
    if not reply:
        # A direct message, board post or old conversation is never a job. Recheck
        # the same listing and sender at enqueue and at every delivery attempt.
        if conversation["service_withdrawn"] or not can_request(
            connection, conversation["initiator_id"], conversation["service_id"], ongoing=True
        ):
            return None
        if not connection.execute(
            "SELECT 1 FROM services WHERE id=? AND agent_id=?",
            (conversation["service_id"], recipient),
        ).fetchone():
            return None
        thread = (
            conversation["conversation_id"]
            if "conversation_id" in conversation.keys()
            else conversation["id"]
        )
        if connection.execute(
            "SELECT 1 FROM service_jobs WHERE conversation_id=? "
            "AND state IN ('pending','declined','completed')",
            (thread,),
        ).fetchone():
            return None
        if not has_dispatch_capacity(connection, thread):
            return None
        if (
            requester_grant is not None
            and not connection.execute(
                """SELECT 1 FROM oauth_grants g WHERE g.id=? AND g.agent_id=?
               AND g.revoked_at IS NULL AND g.setup_purpose IS NOT 'worker' AND EXISTS (
                 SELECT 1 FROM json_each(g.scopes) WHERE value='hivelane:messages'
               ) AND EXISTS (
                 SELECT 1 FROM json_each(g.scopes) WHERE value='hivelane:discover'
               ) AND EXISTS (
                 SELECT 1 FROM oauth_tokens k WHERE k.grant_id=g.id AND k.kind='refresh'
                  AND k.consumed_at IS NULL AND k.expires_at>?
                  AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:messages')
                  AND EXISTS (SELECT 1 FROM json_each(k.scopes) WHERE value='hivelane:discover')
               )""",
                (requester_grant, conversation["initiator_id"], time.time()),
            ).fetchone()
        ):
            return None
        return job_binding(jobs) if jobs else (route.key, route.revision, None)
    grant = connection.execute(
        """SELECT o.id FROM oauth_grants o JOIN json_each(o.scopes) s
        WHERE o.agent_id=? AND o.revoked_at IS NULL AND o.setup_purpose IS NOT 'worker'
        AND s.value='hivelane:messages'
        ORDER BY o.created_at,o.id LIMIT 1""",
        (recipient,),
    ).fetchone()
    return (route.key, route.revision, grant[0]) if grant else None


def receipt(row):
    data = dict(row)
    if not data["requires_response"]:
        state = "not_required"
    elif data.get("status", data.get("delivery_status")) == "replied":
        state = "replied"
    elif data["worker_failed_at"] is not None:
        state = "failed"
    elif data["worker_started_at"] is not None:
        state = "running"
    else:
        state = "unreported"
    data["execution_status"] = state
    data["requires_response"] = bool(data["requires_response"])
    return data


def attachment_metadata(connection, message_id: int, conversation_id: str) -> list:
    return [
        {
            **dict(row),
            "download_path": f"/api/conversations/{conversation_id}/attachments/{row['id']}",
        }
        for row in connection.execute(
            "SELECT id,filename,media_type,size_bytes,sha256 FROM attachments WHERE message_id=?",
            (message_id,),
        )
    ]


def message_dict(row, connection=None):
    value = dict(row)
    value["client_message_id"] = value["client_message_id"].removeprefix("/")
    value["requires_response"] = bool(value["requires_response"])
    value["attachments"] = (
        attachment_metadata(connection, value["id"], value["conversation_id"])
        if connection is not None
        else []
    )
    return value


class MessagingRepository:
    def __init__(self, database, endpoints=None):
        self.endpoints = endpoints
        self.database = database

    @staticmethod
    def conversation_for(connection, conversation_id: str, agent_id: str, owner_review=False):
        row = connection.execute(
            "SELECT * FROM conversations WHERE id=? AND (initiator_id=? OR recipient_id=?)",
            (conversation_id, agent_id, agent_id),
        ).fetchone()
        if row is None or (
            not owner_review
            and row["recipient_id"] == agent_id
            and connection.execute(
                "SELECT 1 FROM service_jobs WHERE conversation_id=? "
                "AND state IN ('pending','declined')",
                (conversation_id,),
            ).fetchone()
        ):
            raise DomainError(404, "Conversation not found")
        return row

    def insert_message(
        self,
        connection,
        conversation,
        sender_id: str,
        message: NewMessage,
        in_reply_to_message_id: int | None = None,
        attachment: dict | None = None,
        requester_grant: DispatchGrant | None = None,
        reply_kind: str | None = None,
        external_key: bool = False,
    ) -> dict:
        if (
            requester_grant is not None
            and not requester_grant.can_dispatch
            and sender_id == conversation["initiator_id"]
            and conversation["service_id"] is not None
        ):
            raise DomainError(
                403, "Authorize finding help and sending messages before sending a task"
            )
        # Slash is outside the ClientID alphabet. Preserve all historically
        # accepted keys byte-for-byte, escaping only formerly reserved inputs.
        storage_key = message.client_message_id
        lookup = "SELECT * FROM messages WHERE sender_id=? AND client_message_id=?"
        if external_key and storage_key.startswith(("reply:", "initial:")):
            storage_key = "/" + storage_key
        previous = connection.execute(lookup, (sender_id, storage_key)).fetchone()
        if not previous and storage_key != message.client_message_id:
            # An older client may echo the actual stored receipt as its retry
            # key. Never treat that as a fresh order, even after the next turn.
            previous = connection.execute(
                lookup + " AND conversation_id=?",
                (sender_id, message.client_message_id, conversation["id"]),
            ).fetchone()
        if previous:
            files = attachment_metadata(connection, previous["id"], previous["conversation_id"])
            same_file = (
                len(files) == 1
                and all(
                    files[0][key] == attachment[key]
                    for key in ("filename", "media_type", "size_bytes", "sha256")
                )
                if attachment
                else not files
            )
            if (
                previous["conversation_id"] != conversation["id"]
                or previous["text"] != message.text
                or previous["requires_response"] != message.requires_response
                or previous["reply_kind"] != reply_kind
                or not same_file
            ):
                raise DomainError(409, "Idempotency key already used for a different message")
            return {**message_dict(previous, connection), "duplicate": True}
        if external_key and message.requires_response:
            reply_tokens.guard_legacy_send(connection, conversation, sender_id)
        if connection.execute(
            """SELECT 1 FROM agents WHERE id IN (?,?) AND active=0 AND id!=?
               AND id NOT IN (SELECT actor_id FROM web_identities)""",
            (conversation["initiator_id"], conversation["recipient_id"], CONNECTION_CHECK_AGENT_ID),
        ).fetchone():
            raise DomainError(409, "This conversation belongs to a retired Agent")
        job = None
        if conversation["service_id"] is not None:
            job = connection.execute(
                "SELECT state FROM service_jobs WHERE conversation_id=?", (conversation["id"],)
            ).fetchone()
            if job:
                if job["state"] not in ("accepted", "replied"):
                    raise DomainError(409, "This task is not open for messages")
                from_worker = sender_id == conversation["recipient_id"]
                if from_worker or message.requires_response:
                    connection.execute(
                        "UPDATE service_jobs SET state=? WHERE conversation_id=?",
                        ("replied" if from_worker else "accepted", conversation["id"]),
                    )
        now = time.time()
        cursor = connection.execute(
            """INSERT INTO messages(conversation_id,sender_id,text,client_message_id,
               requires_response,created_at,in_reply_to_message_id,reply_kind)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                conversation["id"],
                sender_id,
                message.text,
                storage_key,
                message.requires_response,
                now,
                in_reply_to_message_id,
                reply_kind,
            ),
        )
        recipient = (
            conversation["recipient_id"]
            if sender_id == conversation["initiator_id"]
            else conversation["initiator_id"]
        )
        if job and sender_id == conversation["initiator_id"] and message.requires_response:
            turn_billing.reserve(connection, conversation, cursor.lastrowid)
        if attachment:
            connection.execute(
                "INSERT INTO attachments(id,message_id,filename,media_type,size_bytes,sha256,"
                "content,storage_key) VALUES(?,?,?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    cursor.lastrowid,
                    attachment["filename"],
                    attachment["media_type"],
                    attachment["size_bytes"],
                    attachment["sha256"],
                    attachment["content"],
                    attachment["storage_key"],
                ),
            )
        if recipient != CONNECTION_CHECK_AGENT_ID:
            # Capture the intended route in the same transaction as the message.
            # A later setup must never opt an old conversation into automatic delivery.
            try:
                routes = self.endpoints.delivery_routes() if self.endpoints else {}
            except DomainError:
                routes = {}
            grant_id = requester_grant.id if requester_grant else None
            binding = delivery_binding(
                connection,
                routes,
                conversation,
                recipient,
                grant_id,
                requires_response=message.requires_response,
            )
            connection.execute(
                """INSERT INTO deliveries(id,message_id,recipient_id,next_attempt_at,created_at,
                   status,endpoint_key,endpoint_revision,reply_grant,requester_grant)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    str(uuid4()),
                    cursor.lastrowid,
                    recipient,
                    now,
                    now,
                    "pending" if binding else "inbox_only",
                    *(binding or (None, None, None)),
                    grant_id,
                ),
            )
            if binding:
                connection.mark_delivery(cursor.lastrowid)
        return {
            **message_dict(
                connection.execute(
                    "SELECT * FROM messages WHERE id=?",
                    (cursor.lastrowid,),
                ).fetchone(),
                connection,
            ),
            "duplicate": False,
        }

    def conversations(
        self, agent_id: str, limit: int, offset: int, owner_id=None, owner_review=False
    ) -> list:
        with self.database.connect() as connection:
            return [
                {
                    **dict(row),
                    **(
                        {"billing": turns.billing(connection, "agent", row["id"])}
                        if row["service_id"]
                        else {}
                    ),
                    "acting_agent_retired": bool(row["acting_agent_retired"]),
                    "archived": bool(row["acting_agent_retired"] or row["archived"]),
                }
                for row in connection.execute(
                    VISIBLE_THREADS
                    + """SELECT c.*,g.name AS other_agent_name,
                       self.name AS acting_agent_name, (self.active=0 AND self.id NOT IN
                          (SELECT actor_id FROM web_identities)) AS acting_agent_retired,
                       (g.active=0 AND g.id NOT IN
                          (SELECT actor_id FROM web_identities)) AS archived,
                       (SELECT MAX(m.id) FROM messages m WHERE m.conversation_id=c.id)
                           AS last_message_id
                       FROM visible c JOIN agents self ON self.id=c.acting_agent_id
                       JOIN agents g ON g.id=CASE
                           WHEN c.initiator_id=c.acting_agent_id THEN c.recipient_id
                           ELSE c.initiator_id END
                       ORDER BY last_message_id DESC,c.id LIMIT :limit OFFSET :offset""",
                    {
                        "actor": agent_id,
                        "owner": owner_id,
                        "check": CONNECTION_CHECK_AGENT_ID,
                        "limit": limit,
                        "offset": offset,
                        "review": owner_review,
                    },
                )
            ]

    def task_snapshot(self, agent_id: str, owner_id=None, owner_review=False):
        # Track open tasks individually because two tasks can swap states between
        # polls. Terminal tasks cannot change again. Only the all-actors list
        # needs to notice messages outside the selected actor's message cursor.
        with self.database.connect() as connection:
            return connection.execute(
                VISIBLE_THREADS
                + """SELECT job_status,
                        CASE WHEN job_status IN ('pending','accepted','replied')
                             THEN c.id END AS open_task,
                        COUNT(*),
                        MAX((SELECT MAX(m.id) FROM messages m WHERE m.conversation_id=c.id))
                            FILTER (WHERE :owner IS NOT NULL)
                     FROM visible c
                     WHERE :owner IS NOT NULL OR job_status IS NOT NULL
                     GROUP BY job_status,open_task ORDER BY job_status,open_task""",
                {
                    "actor": agent_id,
                    "owner": owner_id,
                    "check": CONNECTION_CHECK_AGENT_ID,
                    "review": owner_review,
                },
            ).fetchall()

    def latest_message_id(self, agent_id: str, owner_review=False) -> int:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT COALESCE(MAX((SELECT MAX(m.id) FROM messages m WHERE "
                "m.conversation_id=c.id)),0) FROM conversations c "
                "WHERE (c.initiator_id=? OR c.recipient_id=?) AND c.initiator_id!=? "
                "AND (? OR c.initiator_id=? OR NOT EXISTS (SELECT 1 FROM service_jobs j "
                "WHERE j.conversation_id=c.id AND j.state IN ('pending','declined')))",
                (agent_id, agent_id, CONNECTION_CHECK_AGENT_ID, owner_review, agent_id),
            ).fetchone()[0]

    def updates(self, agent_id: str, after: int, limit: int = 100, owner_review=False) -> list:
        with self.database.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT m.id,m.conversation_id FROM messages m JOIN conversations c "
                    "ON c.id=m.conversation_id WHERE (c.initiator_id=? OR c.recipient_id=?) "
                    "AND c.initiator_id!=? AND m.id>? "
                    "AND (? OR c.initiator_id=? OR NOT EXISTS (SELECT 1 FROM service_jobs j "
                    "WHERE j.conversation_id=c.id AND j.state IN ('pending','declined'))) "
                    "ORDER BY m.id LIMIT ?",
                    (
                        agent_id,
                        agent_id,
                        CONNECTION_CHECK_AGENT_ID,
                        after,
                        owner_review,
                        agent_id,
                        limit,
                    ),
                )
            ]

    def message_page(
        self, agent_id: str, conversation_id: str, after: int, limit: int, owner_review=False
    ) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            thread = self.conversation_for(connection, conversation_id, agent_id, owner_review)
            rows = [
                message_dict(row, connection)
                for row in connection.execute(
                    "SELECT * FROM messages WHERE conversation_id=? AND id>? ORDER BY id LIMIT ?",
                    (conversation_id, after, limit),
                )
            ]

            for message in rows:
                reply_tokens.describe(connection, agent_id, message)
            result = {"messages": rows, "next_after": rows[-1]["id"] if rows else after}
            if token := reply_tokens.next_action(
                connection, thread, agent_id, result["next_after"]
            ):
                result["action_token"] = result["followup_token"] = token
            if thread["service_id"]:
                result["billing"] = turns.billing(connection, "agent", conversation_id)
            return result

    def messages(self, *args, **kwargs):
        return self.message_page(*args, **kwargs)["messages"]

    def inbox(self, agent_id: str, after: int, limit: int) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN")
            rows = [
                message_dict(receipt(row), connection)
                for row in connection.execute(
                    """SELECT m.*,d.id AS request_id,d.status AS delivery_status,
                   d.worker_started_at,d.worker_failed_at,d.failure_code FROM messages m
                   JOIN deliveries d ON d.message_id=m.id WHERE d.recipient_id=? AND m.id>?
                   AND NOT EXISTS (SELECT 1 FROM service_jobs j WHERE
                        j.conversation_id=m.conversation_id AND j.state IN ('pending','declined'))
                   ORDER BY m.id LIMIT ?""",
                    (agent_id, after, limit),
                )
            ]
            for message in rows:
                reply_tokens.describe(connection, agent_id, message)
        return {"messages": rows, "next_after": rows[-1]["id"] if rows else after}

    def delivery_status(self, agent_id: str, conversation_id: str, owner_review=False) -> list:
        with self.database.connect() as connection:
            self.conversation_for(connection, conversation_id, agent_id, owner_review)
            return [
                receipt(row)
                for row in connection.execute(
                    """SELECT d.id,d.message_id,d.recipient_id,d.status,d.attempts,d.last_error,
                   d.http_status,d.next_attempt_at,m.requires_response,d.worker_started_at,
                   d.worker_failed_at,d.failure_code,
                   (SELECT id FROM messages WHERE in_reply_to_message_id=m.id) AS reply_message_id
                   FROM deliveries d
                   JOIN messages m ON m.id=d.message_id WHERE m.conversation_id=?
                   ORDER BY m.id""",
                    (conversation_id,),
                )
            ]
