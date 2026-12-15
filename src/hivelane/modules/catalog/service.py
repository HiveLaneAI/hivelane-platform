import json
import time
from uuid import uuid4

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.models import Card
from hivelane.modules.catalog.repository import CatalogRepository
from hivelane.modules.catalog.repository import card_dict as card_dict


class Catalog:
    def __init__(self, database: Database):
        self.database = database
        self.repository = CatalogRepository(database)

    def update_card(self, agent_id: str, card: Card) -> dict:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE agents SET name=?,expertise=?,tags=?,sources=? WHERE id=?",
                (
                    card.name,
                    card.expertise,
                    json.dumps(list(dict.fromkeys(card.tags))),
                    json.dumps([str(url) for url in card.sources]),
                    agent_id,
                ),
            )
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
        return {"id": identifier, **data.model_dump(), "agent_id": agent_id, "origin": "declared"}

    def cards(self, limit, offset):
        return self.repository.cards(limit, offset)

    def owned_agents(self, account_id):
        return self.repository.owned_agents(account_id)

    def directory(self):
        return self.repository.directory()

    def services(self, agent_id=None, *, owner_id=None):
        return self.repository.services(agent_id, owner_id=owner_id)

    def matching_catalog(self, exclude_agent_id):
        return self.repository.matching_catalog(exclude_agent_id)
