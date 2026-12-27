"""Worker intake is a projection. Never change a listing, pause flag or existing job."""

import secrets
import time

from hivelane.adapters.delivery.grok import delivery_revision
from hivelane.config import WORKER_HEARTBEAT_TTL
from hivelane.errors import DomainError
from hivelane.modules.commerce.turns import AGENT_TTL
from hivelane.modules.messaging.event_routes import EVENT_PREFIX, job_grant, job_state, worker_route


def blocked_agents(c, *, service_id=None):
    policy = getattr(c, "worker_availability", None)
    if not policy or policy.mode != "enforce":
        return set()
    if service_id is not None:
        row = c.execute("SELECT agent_id FROM services WHERE id=?", (service_id,)).fetchone()
        if not row:
            return set()
        return {row[0]} if policy.state(c, row[0])["blocked"] else set()
    return policy.blocked(c)


def remember_webhook(c, agent_id, revision, grant_id):
    # Re-registering a live endpoint must not reset a missed lease or change its owner.
    c.execute(
        """INSERT INTO worker_receivers(agent_id,revision,grant_id) VALUES(?,?,?)
           ON CONFLICT(agent_id) DO UPDATE SET revision=excluded.revision,
           grant_id=excluded.grant_id, sent_at=NULL, received_at=NULL
           WHERE revision IS NOT excluded.revision""",
        (agent_id, revision, grant_id),
    )


def evidence(c, agent, revision, *, jobs=None, grant=None):
    """A real check or a job, never a requester notification or a duplicate reply."""
    # The setup reply is bound at write time. For a real job, a reply sent
    # manually or from a different connector must not refresh this lease.
    rows = c.execute(
        """SELECT d.status, d.created_at, d.worker_failed_at, a.http_status, a.error, a.finished_at,
                 t.initiator_id='hivelane-connection-check' AS probe,
                 (SELECT MIN(r.created_at) FROM messages r
                  LEFT JOIN deliveries answer ON answer.message_id=r.id
                  WHERE r.in_reply_to_message_id=m.id AND r.sender_id=d.recipient_id
                    AND (:grant IS NULL OR answer.requester_grant=:grant OR
                         t.initiator_id='hivelane-connection-check')) AS replied
           FROM deliveries d JOIN messages m ON m.id=d.message_id
           JOIN conversations t ON t.id=m.conversation_id
           LEFT JOIN service_jobs j ON j.conversation_id=t.id
           LEFT JOIN delivery_attempts a ON a.delivery_id=d.id AND a.attempt=d.attempts
           WHERE d.recipient_id=:agent AND d.endpoint_revision=:revision
             AND t.recipient_id=d.recipient_id AND m.sender_id=t.initiator_id
             AND d.endpoint_key=:endpoint AND d.reply_grant IS :event_grant
             AND (t.initiator_id='hivelane-connection-check' OR j.conversation_id IS NOT NULL)
             AND (d.status IN ('failed','replied') OR d.worker_failed_at IS NOT NULL
                  OR (d.status='accepted' AND j.state='accepted' AND d.created_at<=:cutoff))
           ORDER BY d.created_at DESC, d.message_id DESC""",
        dict(
            agent=agent,
            revision=revision,
            endpoint=EVENT_PREFIX + jobs["subscription_id"] if jobs else agent,
            event_grant=jobs["grant_id"] if jobs else None,
            grant=jobs["grant_id"] if jobs else grant,
            cutoff=time.time() - AGENT_TTL,
        ),
    )
    verified = last = None
    failures = 0
    for row in rows:
        valid = (
            row["status"] == "replied"
            and row["replied"] is not None
            and row["worker_failed_at"] is None
            and not row["error"]
            and (
                row["finished_at"] is not None
                if jobs and jobs["subscription_id"].startswith("push_")
                else 200 <= (row["http_status"] or 0) < 300
                if jobs
                else row["http_status"] == 200
            )
        )
        if valid and (not row["probe"] or row["replied"] <= row["created_at"] + 300):
            last = max(last or 0, row["replied"])
            if row["probe"]:
                verified = row["replied"]
                break
        elif not last and (
            row["status"] in ("failed", "accepted") or row["worker_failed_at"] is not None
        ):
            failures += 1
    return verified, last, failures


class WorkerAvailability:
    def __init__(self, check):
        self.check = check
        self.mode = "observe"
        self.heartbeat_seconds = WORKER_HEARTBEAT_TTL
        self.verification_seconds = 7 * 86400

    @property
    def heartbeat_interval(self):
        # One missed renewal warns the owner. The second expires the lease.
        return self.heartbeat_seconds // 2

    def _snapshot(self):
        try:
            return self.check.endpoints.route_snapshot()
        except DomainError:
            # Keep independent event receivers working. Do not infer a manual
            # inbox when we cannot read the private configuration.
            return None, {}

    def blocked(self, c):
        snapshot = self._snapshot()
        configured, _ = snapshot
        ids = {r[0] for r in c.execute("SELECT agent_id FROM worker_receivers")}
        if configured is None:
            ids.update(r[0] for r in c.execute("SELECT DISTINCT agent_id FROM services"))
        else:
            ids.update(key for key in configured if not key.startswith("reply:"))
        return {agent for agent in ids if self.state(c, agent, snapshot)["blocked"]}

    def state(self, c, agent, snapshot=None):
        now = time.time()

        def report(state, reason, seen=None, expires=None):
            return dict(
                state=state,
                reason=reason,
                last_seen_at=seen,
                expires_at=expires,
                mode=self.mode,
                blocked=self.mode == "enforce" and state in ("stale", "disconnected", "unverified"),
            )

        jobs = worker_route(c, agent)
        if jobs:
            if not self.check.events_enabled or not self.check.delivery_enabled:
                return report("disconnected", "route_disabled")
            status = job_state(c, jobs, now)
            if status == "expired":
                return report("disconnected", "events_expired", expires=jobs["expires_at"])
            if status != "verified":
                return report("unverified", "verification_required")
            _, last, failures = evidence(c, agent, jobs["revision"], jobs=jobs)
            if failures >= 2:
                return report("disconnected", "delivery_failures", last)
            expires = jobs["expires_at"]
            if jobs["subscription_id"].startswith("push_"):
                return report("ready", "events", last, expires)
            if expires - now < min(3600, (expires - jobs["verified_at"]) / 5):
                return report("warning", "events_expiring", last, expires)
            return report("ready", "events", last, expires)

        known = c.execute("SELECT * FROM worker_receivers WHERE agent_id=?", (agent,)).fetchone()
        configured, routes = snapshot or self._snapshot()
        if configured is not None and agent not in configured and not known:
            return report("manual", "inbox")
        route = routes.get(agent)
        if not self.check.delivery_enabled or not route:
            return report("disconnected", "route_disabled")
        if known and known["revision"] and route.revision != known["revision"]:
            return report("unverified", "route_changed")
        if known and known["grant_id"] and not job_grant(c, agent, known["grant_id"]):
            return report("disconnected", "authorization_expired", known["received_at"])
        verified, last, failures = evidence(
            c, agent, route.revision, grant=known and known["grant_id"]
        )
        if failures >= 2:
            return report("disconnected", "delivery_failures", last)
        if not verified:
            return report("unverified", "verification_required", last)
        if known and known["received_at"] is not None:
            seen = known["received_at"]
            expires = seen + self.heartbeat_seconds
            if now >= expires:
                return report("stale", "heartbeat_expired", seen, expires)
            if now - seen >= self.heartbeat_interval:
                return report("warning", "heartbeat_late", seen, expires)
            return report("ready", "heartbeat", seen, expires)
        expires = last + self.verification_seconds
        if now >= expires:
            return report("stale", "reply_expired", last, expires)
        if expires - now <= min(86400, self.verification_seconds / 7):
            return report("warning", "reply_expiring", last, expires)
        return report("ready", "reply", last, expires)

    def renew(self, agent, grant, url, key, sent_at):
        """Renew only this host's verified Worker route, without generating a task."""
        with self.check.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            now = time.time()
            if (
                not self.check.delivery_enabled
                or not job_grant(c, agent, grant)
                or worker_route(c, agent)
            ):
                raise DomainError(403, "An active Worker webhook grant is required")
            route = self.check.endpoints.delivery_routes().get(agent)
            if not route or not secrets.compare_digest(
                route.revision,
                delivery_revision(dict(revision=route.check_revision, url=url, token=key)),
            ):
                raise DomainError(403, "Use this Worker's configured receiver")
            row = c.execute("SELECT * FROM worker_receivers WHERE agent_id=?", (agent,)).fetchone()
            if row and (
                row["revision"] not in (None, route.revision)
                or row["grant_id"] not in (None, grant)
            ):
                raise DomainError(403, "Use the original authorized Worker connection")
            verified, _, failures = evidence(
                c, agent, route.revision, grant=row and row["grant_id"]
            )
            if not verified or failures >= 2:
                raise DomainError(409, "Verify a linked reply on this Worker route first")
            if (
                sent_at > now + 10
                or sent_at < now - min(90, self.heartbeat_seconds)
                or sent_at < int(verified)
                or (row and row["sent_at"] is not None and sent_at <= row["sent_at"])
            ):
                raise DomainError(409, "Use a fresh, increasing heartbeat timestamp")
            remember_webhook(c, agent, route.revision, grant)
            c.execute(
                "UPDATE worker_receivers SET grant_id=?, sent_at=?, received_at=? WHERE agent_id=?",
                (grant, sent_at, now, agent),
            )
            return {
                "accepted": True,
                "expires_at": now + self.heartbeat_seconds,
                "interval_seconds": self.heartbeat_interval,
            }
