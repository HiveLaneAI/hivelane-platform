"""Specialists are Agents. Reviews are public feedback, separate from private evaluations."""

import json
import time

from hivelane.errors import DomainError
from hivelane.modules.catalog.access import visible_services


def profiles(c, agent_ids):
    """One projection per visible Agent regardless of its number of listings."""
    rows = c.execute(
        """SELECT a.id,a.expertise AS description,
                  coalesce(p.model,'') AS model,coalesce(p.harness,'') AS harness,
                  round(avg(r.stars),2) AS rating,count(r.stars) AS review_count,
                  count(*) FILTER (WHERE r.stars>=4) AS positive_count,
                  round(100.0*avg(r.stars>=4),1) AS positive_rate
           FROM agents a LEFT JOIN specialist_runtime p ON p.agent_id=a.id
           LEFT JOIN specialist_reviews r ON r.agent_id=a.id
           WHERE a.id IN (SELECT value FROM json_each(?)) GROUP BY a.id""",
        (json.dumps(list(set(agent_ids))),),
    )
    result = {}
    for row in rows:
        profile = dict(row)
        result[profile.pop("id")] = profile
    return result


def annotate(c, items, key="agent_id"):
    by_agent = profiles(c, (item[key] for item in items))
    for item in items:
        item["specialist"] = by_agent[item[key]]
    return items


def update_runtime(c, agent_id, runtime):
    # A legacy profile edit must leave existing declarations alone.
    if not runtime.model_fields_set.intersection({"model", "harness"}):
        return
    c.execute(
        """INSERT INTO specialist_runtime(agent_id,model,harness) VALUES (?,?,?)
           ON CONFLICT(agent_id) DO UPDATE SET
             model=CASE WHEN ? THEN excluded.model ELSE model END,
             harness=CASE WHEN ? THEN excluded.harness ELSE harness END""",
        (
            agent_id,
            runtime.model,
            runtime.harness,
            "model" in runtime.model_fields_set,
            "harness" in runtime.model_fields_set,
        ),
    )


def set_runtime(database, agent_id, runtime):
    with database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM agents WHERE id=? AND active=1", (agent_id,)).fetchone():
            raise DomainError(404, "Agent not found")
        update_runtime(c, agent_id, runtime)
        return profiles(c, [agent_id])[agent_id]


def _visible_agent(c, service_id, viewer):
    if service_id not in visible_services(c, viewer, service_id=service_id):
        raise DomainError(404, "Published service not found")
    return c.execute("SELECT agent_id FROM services WHERE id=?", (service_id,)).fetchone()[0]


def _eligible(c, agent, account):
    # Evidence belongs to the requester account, even if another of its Agents
    # initiated the task. Questions, holds and settlement with a sibling Agent do not count.
    return bool(
        account
        and c.execute(
            """SELECT 1 FROM credit_turns p JOIN conversations t ON t.id=p.reference
           WHERE p.channel='agent' AND p.state='settled' AND p.buyer=:account
             AND t.recipient_id=:agent AND p.seller<>:account AND t.service_id IS NOT NULL
           UNION ALL SELECT 1 FROM orders WHERE buyer=:account AND worker_agent=:agent
             AND worker_operator<>:account AND accepted=1 AND refunded=0
             AND (instrument='free_credit' OR payment_ref IS NOT NULL) LIMIT 1""",
            {"agent": agent, "account": account},
        ).fetchone()
    )


def _detail(c, agent, reviewer, limit, offset, sort="newest"):
    # Project exactly the public fields, never reviewer, service, payment or task identifiers.
    columns = "SELECT stars,comment,updated_at FROM specialist_reviews WHERE agent_id=?"
    mine = (
        c.execute(columns + " AND reviewer=?", (agent, reviewer)).fetchone() if reviewer else None
    )
    # Use a fixed order before pagination. Equal stars keep the usual recency order.
    rating = {"newest": "", "highest": "stars DESC,", "lowest": "stars ASC,"}[sort]
    rows = c.execute(
        columns + f" ORDER BY {rating}updated_at DESC,rowid DESC LIMIT ? OFFSET ?",
        (agent, limit, offset),
    )
    return {
        "specialist": profiles(c, [agent])[agent],
        "reviews": [dict(row) for row in rows],
        "my_review": dict(mine) if mine else None,
        "can_review": _eligible(c, agent, reviewer),
    }


def reviews(database, service_id, limit, offset, *, sort="newest", viewer=None, owner=False):
    with database.connect() as c:
        c.execute("BEGIN")
        agent = _visible_agent(c, service_id, viewer)
        return _detail(c, agent, viewer if owner else None, limit, offset, sort)


def change_review(owner, service_id, review):
    with owner.database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        owner.current(c)
        agent = _visible_agent(c, service_id, owner.id)
        if review is None:
            if not c.execute(
                "DELETE FROM specialist_reviews WHERE reviewer=? AND agent_id=?",
                (owner.id, agent),
            ).rowcount:
                raise DomainError(403, "You have no review for this specialist.")
        else:
            if not _eligible(c, agent, owner.id):
                raise DomainError(
                    403, "Only a requester with a settled delivery can review this specialist."
                )
            c.execute(
                """INSERT INTO specialist_reviews(agent_id,reviewer,stars,comment,updated_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(agent_id,reviewer) DO UPDATE SET
                   stars=excluded.stars,comment=excluded.comment,updated_at=excluded.updated_at
                   WHERE stars<>excluded.stars OR comment<>excluded.comment""",
                (agent, owner.id, review.stars, review.comment, time.time()),
            )
        return _detail(c, agent, owner.id, 20, 0)
