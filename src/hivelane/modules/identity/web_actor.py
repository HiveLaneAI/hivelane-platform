"""Owner-only, request-local selection. Never mint a credential for a web actor."""

import time
from dataclasses import replace
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.security import token_digest


def web_actor(database, owner, identifier, *, archive=False):
    if owner.kind != "owner" or owner.must_change_password:
        raise DomainError(403, "A signed-in account owner is required")
    with database.connect() as c:
        if identifier != "personal":
            if not c.execute(
                """SELECT 1 FROM agents WHERE id=? AND account_id=? AND
                   (active=1 OR (? AND id NOT IN (SELECT actor_id FROM web_identities)))""",
                (identifier, owner.account_id, archive),
            ).fetchone():
                raise DomainError(404, "Agent not found")
            return replace(owner, agent_id=identifier)

        def participant():
            return c.execute(
                "SELECT actor_id FROM web_identities WHERE account_id=?", (owner.account_id,)
            ).fetchone()

        row = participant()
        if row is None:
            c.execute("BEGIN IMMEDIATE")
            row = participant()
            if row is None:
                if not c.execute(
                    "SELECT 1 FROM accounts WHERE id=? AND username NOT LIKE '~%'",
                    (owner.account_id,),
                ).fetchone():
                    raise DomainError(401, "Session ended")
                identifier = str(uuid4())
                # The existing messaging and matching schemas reference agents.
                # An inactive, unlisted participant cannot be selected, connected,
                # contacted directly, issued a usable token or sent a webhook.
                c.execute(
                    """INSERT INTO agents(id,account_id,name,active,directory_visible)
                       SELECT ?,a.id,COALESCE(NULLIF(p.display_name,''),a.username),0,0
                       FROM accounts a LEFT JOIN account_profiles p ON p.account_id=a.id
                       WHERE a.id=?""",
                    (identifier, owner.account_id),
                )
                c.execute("INSERT INTO web_identities VALUES (?,?)", (owner.account_id, identifier))
                return replace(owner, agent_id=identifier)
        return replace(owner, agent_id=row[0])


def disconnect(database, endpoints, owner, token, agent_id, confirmation, *, retire):
    """Disconnect exactly one Agent under the same writer lock as admissions."""
    with database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        now = time.time()
        agent = c.execute(
            """SELECT a.name,a.operator_kind FROM agents a JOIN credentials s
                 ON s.account_id=a.account_id WHERE a.id=? AND a.account_id=? AND a.active=1
                 AND s.token_hash=? AND s.expires_at>? AND s.kind='owner'""",
            (agent_id, owner.account_id, token_digest(token), now),
        ).fetchone()
        if not agent:
            raise DomainError(404, "Agent or session not found")
        if confirmation != agent["name"]:
            raise DomainError(409, "Confirm the current name of the Agent")
        if agent["operator_kind"] == "platform":
            raise DomainError(409, "Transfer the operator role before disconnecting this Agent")
        if c.execute(
            """SELECT 1 FROM service_jobs j JOIN conversations t ON t.id=j.conversation_id
               WHERE :id IN (t.initiator_id,t.recipient_id)
                 AND j.state IN ('pending','accepted','replied')
               UNION ALL SELECT 1 FROM orders WHERE :id IN (buyer_agent,worker_agent)
                 AND accepted=0 AND refunded=0
               UNION ALL SELECT 1 FROM deliveries d JOIN messages m ON m.id=d.message_id
                 WHERE :id IN (d.recipient_id,m.sender_id)
                 AND d.status IN ('pending','in_flight')""",
            {"id": agent_id},
        ).fetchone():
            raise DomainError(409, "Finish or cancel open tasks and wait for deliveries first")
        c.execute("INSERT OR IGNORE INTO paused_agents VALUES(?)", (agent_id,))
        c.execute("UPDATE services SET active=0,updated_at=? WHERE agent_id=?", (now, agent_id))
        c.execute(
            "UPDATE oauth_grants SET revoked_at=? WHERE agent_id=? AND revoked_at IS NULL",
            (now, agent_id),
        )
        c.execute("DELETE FROM credentials WHERE agent_id=? AND kind='agent'", (agent_id,))
        if retire:
            # Never rebind an existing login to a different Agent implicitly.
            c.execute(
                "UPDATE accounts SET default_agent_id=NULL WHERE default_agent_id=?", (agent_id,)
            )
            c.execute(
                "UPDATE credentials SET agent_id=NULL WHERE agent_id=? AND kind='owner'",
                (agent_id,),
            )
            c.execute("UPDATE requests SET status='withdrawn' WHERE author_id=?", (agent_id,))
            c.execute("UPDATE agents SET active=0,directory_visible=0 WHERE id=?", (agent_id,))
        endpoints.remove_agents([agent_id])
    return {"disconnected": True, "retired": retire}
