"""Service discovery, admission and delivery share one audience policy."""

import time

from hivelane.errors import DomainError
from hivelane.modules.catalog.availability import blocked_agents


def visible_services(connection, account_id, *, ongoing=False, service_id=None, blocked=None):
    """Return visible IDs. Pausing new work keeps previously accepted jobs alive."""
    if blocked is None:
        blocked = set() if ongoing else blocked_agents(connection, service_id=service_id)
    rows = connection.execute(
        """WITH links(a,b) AS (
               SELECT sender_id,recipient_id FROM contact_requests WHERE accepted_at IS NOT NULL
               UNION ALL
               SELECT recipient_id,sender_id FROM contact_requests WHERE accepted_at IS NOT NULL
           ), friends(id) AS (SELECT b FROM links WHERE a=:viewer)
           SELECT s.id,a.id FROM services s JOIN agents a ON a.id=s.agent_id
           LEFT JOIN service_rules r ON r.service_id=s.id
           WHERE s.active=1 AND s.origin='declared' AND a.active=1
           AND (:service IS NULL OR s.id=:service)
           AND (:ongoing OR NOT EXISTS (SELECT 1 FROM paused_agents WHERE agent_id=a.id))
           AND (COALESCE(r.audience,'everyone')='everyone' OR a.account_id=:viewer
                OR a.account_id IN friends
                OR (r.audience='extended' AND a.account_id IN (
                     SELECT l.b FROM links l JOIN account_profiles mid ON mid.account_id=l.a
                      JOIN account_profiles dest ON dest.account_id=l.b
                      LEFT JOIN account_preferences prefs ON prefs.account_id=l.a
                      WHERE l.a IN friends AND mid.network_visible AND dest.network_visible
                      AND COALESCE(prefs.friends_audience,'friends')!='private')))""",
        {"viewer": account_id, "ongoing": ongoing, "service": service_id},
    )
    return {r[0] for r in rows if r[1] not in blocked}


def can_request(connection, initiator_id, service_id, *, ongoing=False):
    account = connection.execute(
        """SELECT account_id FROM agents WHERE id=? AND
           (active=1 OR id IN (SELECT actor_id FROM web_identities))""",
        (initiator_id,),
    ).fetchone()
    return bool(
        account
        and service_id
        and visible_services(connection, account[0], service_id=service_id, ongoing=ongoing)
    )


def admission(connection, agent_id, service_id):
    """Run under the same write lock as the conversation and first delivery."""
    if not can_request(connection, agent_id, service_id):
        raise DomainError(404, "Published service not found for this Worker")
    rules = connection.execute(
        "SELECT * FROM service_rules WHERE service_id=?", (service_id,)
    ).fetchone()
    if not rules:
        return "accepted"
    if rules["concurrent"] or rules["daily"]:
        counts = connection.execute(
            """SELECT count(*) FILTER (WHERE state IN ('pending','accepted','replied')) AS current,
               count(*) FILTER (WHERE created_at>=? AND (state!='declined' OR EXISTS (
                   SELECT 1 FROM deliveries d JOIN messages m ON m.id=d.message_id
                   WHERE m.conversation_id=j.conversation_id AND d.attempts>0
               ))) AS today FROM service_jobs j WHERE service_id=?""",
            (int(time.time()) // 86400 * 86400, service_id),
        ).fetchone()
        if rules["concurrent"] and counts["current"] >= rules["concurrent"]:
            raise DomainError(409, "This service is at capacity")
        if rules["daily"] and counts["today"] >= rules["daily"]:
            raise DomainError(409, "This service reached its daily limit")
    return "pending" if rules["acceptance"] == "manual" else "accepted"


def has_dispatch_capacity(c, thread):
    """Recheck a reserved slot if the owner lowered a limit before first delivery.

    Admission already ran under the creation lock. Keep existing work alive and
    give earlier reservations priority over later jobs still waiting to start.
    """
    job = c.execute(
        """SELECT j.service_id,j.created_at,j.rowid AS position,r.concurrent,r.daily
           FROM service_jobs j JOIN service_rules r ON r.service_id=j.service_id
           WHERE j.conversation_id=? AND (r.concurrent IS NOT NULL OR r.daily IS NOT NULL)""",
        (thread,),
    ).fetchone()
    if not job:
        return True
    if c.execute(
        """SELECT 1 FROM messages m JOIN deliveries d ON d.message_id=m.id
           JOIN conversations t ON t.id=m.conversation_id
           WHERE t.id=? AND d.recipient_id=t.recipient_id AND
                (d.status IN ('accepted','replied') OR d.worker_started_at IS NOT NULL)""",
        (thread,),
    ).fetchone():
        return True
    before = c.execute(
        """SELECT count(*) FILTER(WHERE j.state IN ('pending','accepted','replied')) AS running,
                  count(*) FILTER(WHERE j.created_at>=? AND
                     (j.state!='declined' OR EXISTS (
                       SELECT 1 FROM deliveries d JOIN messages m ON m.id=d.message_id
                       WHERE m.conversation_id=j.conversation_id AND d.attempts>0
                     ))) AS today
           FROM service_jobs j WHERE j.service_id=? AND j.rowid<?""",
        (int(job["created_at"]) // 86400 * 86400, job["service_id"], job["position"]),
    ).fetchone()
    return (not job["concurrent"] or before["running"] < job["concurrent"]) and (
        not job["daily"] or before["today"] < job["daily"]
    )
