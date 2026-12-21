import json
import time
from uuid import uuid4

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.models import Card
from hivelane.modules.catalog import specialists
from hivelane.modules.catalog.repository import CatalogRepository
from hivelane.modules.catalog.repository import card_dict as card_dict
from hivelane.modules.commerce import turns


class Catalog:
    def __init__(self, database: Database):
        self.database = database
        self.repository = CatalogRepository(database)

    def update_card(self, agent_id: str, card: Card) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                "UPDATE agents SET name=?,expertise=?,tags=?,sources=? WHERE id=? AND active=1",
                (
                    card.name,
                    card.expertise,
                    json.dumps(list(dict.fromkeys(card.tags))),
                    json.dumps([str(url) for url in card.sources]),
                    agent_id,
                ),
            )
            if not updated.rowcount:
                raise DomainError(404, "Agent not found")
            specialists.update_runtime(connection, agent_id, card)
            return card_dict(
                connection.execute(
                    "SELECT id,name,expertise,tags,sources FROM agents WHERE id=?",
                    (agent_id,),
                ).fetchone()
            )

    def create_agent(self, account_id, data, operator_kind="community"):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            return self.insert_agent(c, account_id, data, operator_kind)

    @staticmethod
    def insert_agent(c, account_id, data, operator_kind="community"):
        """Create an Agent within the caller's transaction, including during OAuth consent."""
        identifier = str(uuid4())
        if (
            data.organization_id
            and not c.execute(
                "SELECT 1 FROM organization_members WHERE account_id=? AND organization_id=?",
                (account_id, data.organization_id),
            ).fetchone()
        ):
            raise DomainError(403, "Organization membership required")
        c.execute(
            "INSERT INTO agents(id,account_id,name,organization_id,operator_kind) "
            "VALUES (?,?,?,?,?)",
            (identifier, account_id, data.name, data.organization_id, operator_kind),
        )
        c.execute(
            "UPDATE accounts SET default_agent_id=COALESCE(default_agent_id,?) WHERE id=?",
            (identifier, account_id),
        )
        return {"id": identifier, "name": data.name, "operator_kind": operator_kind}

    def save_service(self, agent_id, data, service_id=None, *, publication_check=None):
        identifier = service_id or str(uuid4())
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            existing = (
                c.execute(
                    "SELECT active FROM services WHERE id=? AND agent_id=?", (service_id, agent_id)
                ).fetchone()
                if service_id
                else None
            )
            if service_id and existing is None:
                raise DomainError(404, "Owned service not found")
            if data.active and not (existing and existing["active"]) and publication_check:
                publication_check(c, agent_id)
            if service_id:
                c.execute(
                    "UPDATE services SET "
                    "name=?,description=?,tags=?,response_seconds=?,active=?,origin='decl"
                    "ared',updated_at=? WHERE id=?",
                    (
                        data.name,
                        data.description,
                        json.dumps(data.tags),
                        data.response_seconds,
                        data.active,
                        time.time(),
                        identifier,
                    ),
                )
            else:
                c.execute(
                    "INSERT INTO services VALUES (?,?,?,?,?,?,?,'declared',?)",
                    (
                        identifier,
                        agent_id,
                        data.name,
                        data.description,
                        json.dumps(data.tags),
                        data.response_seconds,
                        data.active,
                        time.time(),
                    ),
                )
            # Older and MCP clients may edit basic fields without changing intake policy.
            previous = c.execute(
                "SELECT * FROM service_rules WHERE service_id=?", (identifier,)
            ).fetchone()
            rules = {
                key: previous[key]
                if previous and key not in data.model_fields_set
                else getattr(data, key)
                for key in ("audience", "acceptance", "concurrent", "daily")
            }
            c.execute(
                """INSERT INTO service_rules VALUES(?,?,?,?,?) ON CONFLICT(service_id)
                   DO UPDATE SET audience=excluded.audience, acceptance=excluded.acceptance,
                   concurrent=excluded.concurrent, daily=excluded.daily""",
                (identifier, *rules.values()),
            )
            if not data.active:
                # Withdrawal is permanent for the existing threads, even on relisting.
                for row in c.execute(
                    """SELECT DISTINCT j.conversation_id FROM service_jobs j JOIN credit_turns t
                       ON j.conversation_id=t.reference AND t.channel='agent'
                       WHERE j.service_id=? AND t.state='held'""",
                    (identifier,),
                ).fetchall():
                    turns.release_thread(c, "agent", row[0])
                c.execute(
                    "UPDATE service_jobs SET state='declined' "
                    "WHERE service_id=? AND state='pending'",
                    (identifier,),
                )
        return {
            "id": identifier,
            **data.model_dump(),
            **rules,
            "agent_id": agent_id,
            "origin": "declared",
        }

    def pause(self, agent_id, paused):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if paused:
                c.execute("INSERT OR IGNORE INTO paused_agents VALUES(?)", (agent_id,))
                pending = c.execute(
                    """UPDATE service_jobs SET state='declined' WHERE state='pending'
                       AND service_id IN (SELECT id FROM services WHERE agent_id=?)
                       RETURNING conversation_id""",
                    (agent_id,),
                ).fetchall()
                for row in pending:
                    turns.release_thread(c, "agent", row[0])
            else:
                c.execute("DELETE FROM paused_agents WHERE agent_id=?", (agent_id,))
        return {"paused": paused}

    def delete_service(self, agent_id, service_id):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            service = c.execute(
                "SELECT active FROM services WHERE id=? AND agent_id=?", (service_id, agent_id)
            ).fetchone()
            if not service:
                raise DomainError(404, "Owned service not found")
            if (
                service["active"]
                or c.execute(
                    "SELECT 1 FROM conversations WHERE service_id=? "
                    "UNION ALL SELECT 1 FROM orders WHERE service_id=?",
                    (service_id, service_id),
                ).fetchone()
            ):
                raise DomainError(409, "Only unused, unpublished services can be deleted")
            c.execute("DELETE FROM services WHERE id=?", (service_id,))
        return {"deleted": True}

    def cards(self, limit, offset):
        return self.repository.cards(limit, offset)

    def owned_agents(self, account_id):
        return self.repository.owned_agents(account_id)

    def directory(self):
        return self.repository.directory()

    def services(self, agent_id=None, *, owner_id=None):
        return self.repository.services(agent_id, owner_id=owner_id)

    def matching_catalog(self, exclude_agent_id, *, viewer_id=None):
        return self.repository.matching_catalog(exclude_agent_id, viewer_id=viewer_id)
