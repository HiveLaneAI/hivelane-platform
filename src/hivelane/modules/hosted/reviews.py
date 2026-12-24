"""Verified feedback and order counts for individual account-owned Skills."""

import json
import time

from hivelane.errors import DomainError
from hivelane.modules.hosted import tasks


def annotate(c, rows):
    """Batch only the caller's authorized listings. Revisions never create another task."""
    if not rows:
        return rows
    ids = json.dumps([row["id"] for row in rows])
    # An author's only task commands are approval and decline. A receipt and
    # non-declined state together distinguish cancellation before and after approval.
    counts = dict(
        c.execute(
            """SELECT t.service_id,count(*) FROM hosted_tasks t
               WHERE t.service_id IN (SELECT value FROM json_each(?))
                 AND t.status NOT IN ('requested','declined')
                 AND EXISTS (SELECT 1 FROM hosted_commands h
                             WHERE h.task_id=t.id AND h.account_id=t.seller)
               GROUP BY t.service_id""",
            (ids,),
        )
    )
    profiles = {}
    for result in c.execute(
        """SELECT s.id,round(avg(r.stars),2) AS rating,count(r.stars) AS review_count,
                  count(*) FILTER (WHERE r.stars>=4) AS positive_count,
                  round(100.0*avg(r.stars>=4),1) AS positive_rate
           FROM hosted_skills s LEFT JOIN hosted_reviews r ON r.service_id=s.id
           WHERE s.id IN (SELECT value FROM json_each(?)) GROUP BY s.id""",
        (ids,),
    ):
        profile = dict(result)
        profiles[profile.pop("id")] = profile
    for row in rows:
        row["accepted_count"] = counts.get(row["id"], 0)
        row["specialist"] = {**profiles[row["id"]], "description": row.get("offer", "")}
    return rows


def eligible(c, skill_id, viewer_id):
    """Check settled delivery evidence for this Skill, including pre-turn billing."""
    return bool(
        viewer_id
        and c.execute(
            """SELECT 1 FROM hosted_tasks t JOIN hosted_skills s ON s.id=t.service_id
               WHERE t.service_id=? AND t.buyer=? AND t.seller=s.owner AND t.buyer<>s.owner
                 AND (EXISTS (SELECT 1 FROM credit_turns p
                              WHERE p.channel='skill' AND p.reference=t.id AND p.state='settled'
                                AND p.buyer=t.buyer AND p.seller=t.seller)
                      OR EXISTS (SELECT 1 FROM hosted_holds h
                                 WHERE h.task_id=t.id AND h.state='settled'
                                   AND h.buyer=t.buyer AND h.seller=t.seller))
               LIMIT 1""",
            (skill_id, viewer_id),
        ).fetchone()
    )


def detail(hosted, c, skill_id, viewer, limit=20, offset=0, sort="newest"):
    row = dict(
        c.execute(
            """SELECT id,offer,
                      CASE WHEN worker_id IS NULL THEN 'local' ELSE 'kiro' END AS runtime
               FROM hosted_skills WHERE id=?""",
            (skill_id,),
        ).fetchone()
    )
    hosted.annotate(c, [row])
    columns = "SELECT stars,comment,updated_at FROM hosted_reviews WHERE service_id=?"
    mine = c.execute(columns + " AND reviewer=?", (skill_id, viewer)).fetchone() if viewer else None
    order = {"newest": "", "highest": "stars DESC,", "lowest": "stars ASC,"}[sort]
    rows = c.execute(
        columns + f" ORDER BY {order}updated_at DESC,rowid DESC LIMIT ? OFFSET ?",
        (skill_id, limit, offset),
    )
    return {
        "accepted_count": row["accepted_count"],
        "specialist": row["specialist"],
        "reviews": [dict(review) for review in rows],
        "my_review": dict(mine) if mine else None,
        "can_review": eligible(c, skill_id, viewer),
    }


def read(hosted, skill_id, limit, offset, sort, session=None, *, viewer=None):
    # Agent discovery uses account visibility without linking reviews to the buyer.
    reviewer = session.account_id if session else None
    if session:
        viewer = reviewer
    ready = hosted.probe(skill_id, viewer)
    with hosted.database.connect() as c:
        c.execute("BEGIN")
        if session:
            hosted.authenticate_session(c, session)
        if not hosted.visible(c, skill_id, viewer, ready):
            raise DomainError(404, "Published service not found")
        return detail(hosted, c, skill_id, reviewer, limit, offset, sort)


def change(hosted, session, skill_id, review):
    viewer = session.account_id
    ready = hosted.probe(skill_id, viewer)
    with hosted._write(session) as c:
        return change_in_transaction(hosted, c, viewer, skill_id, review, ready)


def change_in_transaction(hosted, c, viewer, skill_id, review, ready):
    visible = hosted.visible(c, skill_id, viewer, ready)
    # A reviewer may withdraw their own text after a change of audience.
    # Never return a hidden listing, its reviews or any author metadata.
    if review is None:
        changed = c.execute(
            "DELETE FROM hosted_reviews WHERE reviewer=? AND service_id=?",
            (viewer, skill_id),
        ).rowcount
        if not changed and visible:
            raise DomainError(403, "You have no review for this skill.")
        if not changed:
            raise DomainError(404, "Published service not found")
    else:
        if not visible:
            raise DomainError(404, "Published service not found")
        if not eligible(c, skill_id, viewer):
            raise DomainError(
                403, "Only a requester with a settled delivery can review this skill."
            )
        changed = c.execute(
            """INSERT INTO hosted_reviews(service_id,reviewer,stars,comment,updated_at)
               VALUES(?,?,?,?,?) ON CONFLICT(service_id,reviewer) DO UPDATE SET
               stars=excluded.stars,comment=excluded.comment,updated_at=excluded.updated_at
               WHERE stars<>excluded.stars OR comment<>excluded.comment""",
            (skill_id, viewer, review.stars, review.comment, time.time()),
        ).rowcount
    if changed:
        author = c.execute("SELECT owner FROM hosted_skills WHERE id=?", (skill_id,)).fetchone()
        tasks.notify(c, viewer, author[0])
    return detail(hosted, c, skill_id, viewer) if visible else {"deleted": True}
