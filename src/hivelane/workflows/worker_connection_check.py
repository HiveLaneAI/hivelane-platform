import time
from uuid import uuid4

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.infrastructure.secrets import EndpointStore
from hivelane.models import NewConversation
from hivelane.modules.catalog.availability import WorkerAvailability, remember_webhook
from hivelane.modules.messaging.event_routes import (
    job_grant,
    job_state,
    receiver_revoked,
    task_subscription_count,
    worker_route,
)
from hivelane.modules.messaging.repository import CONNECTION_CHECK_AGENT_ID
from hivelane.security import DUMMY_PASSWORD
from hivelane.workflows.contact_candidate import ContactCandidate

REPLY_TIMEOUT_SECONDS = 300
MIN_START_INTERVAL_SECONDS = 15
TEST_MESSAGE = (
    "Hivelane connection check. Please reply 'Connection received.' No other action is needed."
)


class WorkerConnectionCheck:
    def __init__(
        self,
        database: Database,
        endpoints: EndpointStore,
        delivery_enabled: bool,
        *,
        events_enabled=False,
    ):
        self.events_enabled = events_enabled
        self.database = database
        self.endpoints = endpoints
        self.delivery_enabled = delivery_enabled
        self.contact = ContactCandidate(database, endpoints)
        self.availability = WorkerAvailability(self)

    @staticmethod
    def latest(connection, agent_id, key_pattern):
        return connection.execute(
            """SELECT c.created_at,d.status,d.http_status,d.worker_failed_at,r.text AS reply,
               a.error AS attempt_error,a.http_status AS attempt_http_status
               FROM conversations c JOIN messages m ON m.conversation_id=c.id
               JOIN deliveries d ON d.message_id=m.id AND d.recipient_id=c.recipient_id
               LEFT JOIN delivery_attempts a ON a.delivery_id=d.id AND a.attempt=d.attempts
               LEFT JOIN messages r ON r.in_reply_to_message_id=m.id AND r.sender_id=c.recipient_id
               WHERE c.initiator_id=? AND c.recipient_id=? AND c.client_request_id GLOB ?
               ORDER BY m.id DESC LIMIT 1""",
            (CONNECTION_CHECK_AGENT_ID, agent_id, key_pattern),
        ).fetchone()

    @staticmethod
    def result(row, now):
        if row is None:
            return {"state": "ready"}
        status = row["status"]
        if status == "replied" and row["attempt_http_status"] == 200 and row["reply"] is not None:
            return {"state": "verified", "reply": row["reply"], "started_at": row["created_at"]}
        if (
            row["worker_failed_at"] is not None
            or status in ("failed", "expired", "inbox_only")
            or (status == "replied" and row["attempt_error"])
        ):
            return {
                "state": "failed",
                "http_status": row["http_status"] or row["attempt_http_status"],
            }
        if now >= row["created_at"] + REPLY_TIMEOUT_SECONDS:
            return {"state": "timed_out", "accepted": status == "accepted"}
        return {"state": "accepted" if status == "accepted" else "pending"}

    def describe_agents(self, account_id, agents):
        """Return role and verification flags without disclosing endpoint details."""
        try:
            routes = self.endpoints.delivery_routes() if self.delivery_enabled else {}
        except DomainError:
            routes = {}
        now = time.time()
        with self.database.connect() as c:
            c.execute("BEGIN")
            flags = {
                r["id"]: r
                for r in c.execute(
                    """SELECT id, id IN (SELECT agent_id FROM paused_agents) AS paused,
                   EXISTS(SELECT 1 FROM credentials t WHERE t.account_id=a.account_id
                          AND t.agent_id=a.id AND kind='agent' AND expires_at>?) AS credential,
                   (a.directory_visible=0 AND a.id=(SELECT default_agent_id FROM accounts
                       WHERE id=a.account_id)
                    AND NOT EXISTS(SELECT 1 FROM services s WHERE s.agent_id=a.id)
                    AND NOT EXISTS(SELECT 1 FROM conversations t
                       WHERE t.initiator_id=a.id OR t.recipient_id=a.id)
                    AND NOT EXISTS(SELECT 1 FROM oauth_grants g WHERE g.agent_id=a.id))
                       AS placeholder
                   FROM agents a WHERE account_id=?""",
                    (now, account_id),
                )
            }
            roles = {}
            identified = set()
            for row in c.execute(
                """SELECT agent_id,setup_purpose,identity_verified_at IS NOT NULL AND
                   EXISTS(SELECT 1 FROM json_each(scopes) WHERE value='hivelane:messages')
                   AS verified FROM oauth_grants WHERE account_id=? AND revoked_at IS NULL""",
                (account_id,),
            ):
                identifier = row["agent_id"]
                granted = roles.setdefault(identifier, set())
                for role in ("requester", "worker"):
                    if row["setup_purpose"] in (role, "both"):
                        granted.add(role)
                if row["verified"] and row["setup_purpose"] != "worker":
                    identified.add(identifier)
            for agent in agents:
                identifier = agent["id"]
                flag = flags[identifier]
                credential = bool(flag["credential"])
                agent.update(
                    connected=credential or identifier in roles,
                    credentials_active=credential,
                    paused=bool(flag["paused"]),
                    placeholder=bool(flag["placeholder"] and not credential and not flag["paused"]),
                    roles=sorted(roles.get(identifier, ())),
                )
                agent["worker_availability"] = self.availability.state(c, identifier)
                channels = agent["delivery_channels"] = {}
                for role, key, prefix in (
                    ("worker", identifier, ""),
                    ("requester", f"reply:{identifier}", "reply."),
                ):
                    route = routes.get(key)
                    verified = False
                    state = "configure" if self.delivery_enabled else "delivery_disabled"
                    mode = "webhook" if route else "none"
                    jobs = worker_route(c, identifier) if role == "worker" else None
                    if jobs:
                        mode = "events"
                        state = (
                            job_state(c, jobs, now) if self.events_enabled else "delivery_disabled"
                        )
                        verified = state == "verified"
                    elif route:
                        pattern = f"{prefix}{route.check_revision}:*"
                        row = self.latest(c, identifier, pattern)
                        state = self.result(row, now)["state"]
                        verified = state == "verified" and (
                            role == "worker" or identifier in identified
                        )
                        if role == "requester" and receiver_revoked(
                            c, identifier, route.revision, reply=True
                        ):
                            state, verified = "revoked", False
                    agent[f"{role}_verified"] = verified
                    channels[role] = {"mode": mode, "state": state}
                channels["requester"]["active_task_subscriptions"] = (
                    task_subscription_count(c, identifier) if self.events_enabled else 0
                )

    def require_publication(self, connection, agent_id):
        jobs = worker_route(connection, agent_id)
        if jobs:
            if self.events_enabled and job_state(connection, jobs, time.time()) == "verified":
                return
            raise DomainError(
                409, "Verify job delivery with a linked MCP Events reply before publishing."
            )
        revision = self.endpoints.enabled_revision(agent_id) if self.delivery_enabled else None
        if (
            revision
            and self.result(self.latest(connection, agent_id, f"{revision}:*"), time.time())[
                "state"
            ]
            == "verified"
        ):
            return
        raise DomainError(
            409, "Pass the linked reply test in Incoming requests to list this service."
        )

    def save_job_webhook(self, agent_id, url, key, enabled, *, create_only=False, grant_id=None):
        # Serialize alternate destinations with the final subscribe transaction.
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if worker_route(c, agent_id):
                raise DomainError(409, "Unsubscribe from job events before configuring a Routine.")
            route = self.endpoints.delivery_routes().get(agent_id)
            previous = c.execute(
                "SELECT grant_id,revision FROM worker_receivers WHERE agent_id=?", (agent_id,)
            ).fetchone()
            reverify = False
            if previous and previous[0] and previous[0] != grant_id:
                # A reconnect may claim the same receiver only after the original
                # connection loses its authority. Always require a fresh challenge.
                live = job_grant(c, agent_id, previous[0])
                if grant_id and (live or not job_grant(c, agent_id, grant_id)):
                    raise DomainError(409, "Review the original Worker connection in Hivelane.")
                # The owner can keep the same receiver by saving it again in the browser.
                reverify = not live
                if live and key is None and previous[1] == (route.revision if route else None):
                    # Pausing it with the saved key does not change who registered it.
                    grant_id = previous[0]
            result = self.endpoints.save(
                agent_id, url, key, enabled, create_only=create_only, reverify=reverify
            )
            route = self.endpoints.delivery_routes().get(agent_id)
            remember_webhook(c, agent_id, route.revision if route else None, grant_id)
            return result

    def save_reply_webhook(self, agent_id, url, key, enabled, *, create_only=False, grant_id=None):
        name = f"reply:{agent_id}"
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            route = self.endpoints.delivery_routes().get(name)
            revision = route.revision if route else None
            known = c.execute(
                "SELECT grant_id FROM reply_receivers WHERE agent_id=? AND revision IS ?",
                (agent_id, revision),
            ).fetchone()
            revoked = receiver_revoked(c, agent_id, revision, reply=True)
            if known and not revoked and (grant_id or key is None):
                # Another connection reusing this receiver, or the owner pausing it with the
                # saved key, does not change who registered it.
                grant_id = known["grant_id"]
            saved = self.endpoints.save(
                name, url, key, enabled, create_only=create_only, reverify=revoked
            )
            route = self.endpoints.delivery_routes().get(name)
            c.execute(
                """INSERT INTO reply_receivers(agent_id,revision,grant_id) VALUES(?,?,?)
                   ON CONFLICT(agent_id) DO UPDATE SET revision=excluded.revision,
                   grant_id=excluded.grant_id""",
                (agent_id, route.revision if route else None, grant_id),
            )
        check = self.check(agent_id, reply=True, start=enabled, reuse_verified=True, on_save=True)
        return {**saved, "delivery": {k: v for k, v in check.items() if k != "reply"}}

    def reply_status(self, agent_id):
        result = self.check(agent_id, reply=True)
        with self.database.connect() as c:
            identified = (
                c.execute(
                    """SELECT 1 FROM oauth_grants o, json_each(o.scopes) s WHERE o.agent_id=?
                   AND o.revoked_at IS NULL AND o.identity_verified_at IS NOT NULL
                   AND o.setup_purpose IS NOT 'worker' AND s.value='hivelane:messages' LIMIT 1""",
                    (agent_id,),
                ).fetchone()
                is not None
            )
        return {**result, "communication_ready": identified and result["state"] == "verified"}

    def check(
        self,
        agent_id: str,
        *,
        start: bool = False,
        reply: bool = False,
        reuse_verified: bool = False,
        on_save: bool = False,
        grant_id: str | None = None,
    ) -> dict:
        if not self.delivery_enabled:
            return {"state": "delivery_disabled"}
        if not reply:
            with self.database.connect() as c:
                jobs = worker_route(c, agent_id)
                if jobs:
                    if start:
                        raise DomainError(409, "Use the subscribed host to verify job delivery.")
                    state = (
                        job_state(c, jobs, time.time())
                        if self.events_enabled
                        else "delivery_disabled"
                    )
                    if grant_id and jobs["grant_id"] != grant_id:
                        return {"mode": "events", "state": "other_connection"}
                    return {"mode": "events", "state": state}
        route = self.endpoints.delivery_routes().get(f"reply:{agent_id}" if reply else agent_id)
        if route is None:
            return {"state": "configure"}
        revision = f"reply.{route.check_revision}" if reply else route.check_revision
        with self.database.connect() as connection:
            if start:
                connection.execute("BEGIN IMMEDIATE")
            if reply and receiver_revoked(connection, agent_id, route.revision, reply=True):
                if start:
                    raise DomainError(
                        409,
                        "The connection that registered this webhook was revoked. "
                        "Save or register the webhook again to keep using it.",
                    )
                return {"state": "revoked"}
            now = time.time()
            result = self.result(self.latest(connection, agent_id, f"{revision}:*"), now)
            if (
                not start
                or result["state"] in ("pending", "accepted")
                or (
                    reuse_verified
                    and result["state"] == "verified"
                    and (
                        reply
                        or self.availability.state(connection, agent_id)["reason"]
                        not in (
                            "reply_expired",
                            "delivery_failures",
                            "route_changed",
                            "verification_required",
                        )
                    )
                )
            ):
                return result
            recent = self.latest(connection, agent_id, "reply.*" if reply else "[^r]*")
            earliest = recent["created_at"] + MIN_START_INTERVAL_SECONDS if recent else now
            if earliest > now and not on_save:
                raise DomainError(429, "Wait a few seconds before starting another test.")
            return self.enqueue(connection, agent_id, revision, now, earliest)

    def enqueue(self, connection, agent_id, revision, now, earliest):
        # The private sender has no usable login, credentials, or directory listing.
        connection.execute(
            "INSERT OR IGNORE INTO accounts(id,username,password_hash,created_at) VALUES(?,?,?,?)",
            (CONNECTION_CHECK_AGENT_ID, "!hivelane-connection-check", DUMMY_PASSWORD, now),
        )
        connection.execute(
            "INSERT OR IGNORE INTO agents(id,account_id,name,operator_kind,active) "
            "VALUES(?,?,?,'platform',0)",
            (CONNECTION_CHECK_AGENT_ID, CONNECTION_CHECK_AGENT_ID, "Hivelane connection check"),
        )
        test = self.contact.create_conversation(
            CONNECTION_CHECK_AGENT_ID,
            NewConversation(
                recipient_agent_id=agent_id,
                subject="Hivelane connection check",
                initial_message=TEST_MESSAGE,
                client_request_id=f"{revision}:{uuid4()}",
            ),
            connection,
        )
        if earliest > now:
            connection.execute(
                "UPDATE deliveries SET next_attempt_at=? WHERE message_id=? AND recipient_id=?",
                (earliest, test["message"]["id"], agent_id),
            )
        return {"state": "pending"}
