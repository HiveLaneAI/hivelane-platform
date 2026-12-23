"""Re-evaluate membership in the caller's current database snapshot."""

from hivelane.modules.catalog.audience import NETWORK, permits

MATCH = permits("s.owner", "s.audience")


def published(c, viewer, runtimes, identifier=None):
    return c.execute(
        f"""{NETWORK}
        SELECT s.id,s.title,s.offer,s.needs,s.price,s.updated_at,s.audience,
               a.username AS author,s.worker_id,
               CASE WHEN s.worker_id IS NULL THEN 'local' ELSE 'kiro' END AS runtime
        FROM hosted_skills s JOIN accounts a ON a.id=s.owner
        WHERE s.status='published' AND (:id IS NULL OR s.id=:id)
          AND CASE WHEN s.worker_id IS NULL THEN :local ELSE :kiro END
          AND {MATCH} ORDER BY s.updated_at DESC,s.id""",
        {**runtimes, "viewer": viewer, "id": identifier},
    )


def permits_request(c, identifier, viewer, *, pending=False):
    # Pausing stops new requests. An existing request can still be approved
    # if the buyer remains inside the current audience.
    return c.execute(
        f"""{NETWORK}
        SELECT s.id,s.worker_id,s.owner,s.title,s.price,s.updated_at FROM hosted_skills s
        WHERE s.id=:id AND (s.status='published' OR (:pending AND s.status='paused'))
          AND {MATCH}""",
        {"id": identifier, "viewer": viewer, "pending": pending},
    ).fetchone()
