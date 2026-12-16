import json

from hivelane.db import Database

DIRECTORY_VISIBLE = (
    "(directory_visible=1 OR EXISTS "
    "(SELECT 1 FROM services s WHERE s.agent_id=agents.id AND s.active=1))"
)


def card_dict(row):
    value = dict(row)
    value["tags"] = json.loads(value["tags"])
    value["sources"] = json.loads(value["sources"])
    return value


class CatalogRepository:
    def __init__(self, database: Database):
        self.database = database

    def cards(self, limit: int, offset: int) -> list:
        with self.database.connect() as connection:
            return [
                card_dict(row)
                for row in connection.execute(
                    "SELECT id,name,expertise,tags,sources FROM agents "
                    f"WHERE active=1 AND {DIRECTORY_VISIBLE} ORDER BY id LIMIT ? OFFSET ?",
                    (limit, offset),
                )
            ]

    def owned_agents(self, account_id):
        with self.database.connect() as c:
            return [
                card_dict(row)
                for row in c.execute(
                    "SELECT * FROM agents WHERE account_id=? ORDER BY id", (account_id,)
                )
            ]

    def directory(self):
        # Migrated profiles were never explicitly published as services.
        # Keep the public projection independent of owner and matching fields.
        with self.database.connect() as c:
            rows = c.execute(
                "SELECT s.id,s.name,s.description,s.tags,s.response_seconds,"
                "s.agent_id,a.name AS agent_name FROM services s "
                "JOIN agents a ON a.id=s.agent_id "
                "WHERE a.active=1 AND s.active=1 AND s.origin='declared' ORDER BY s.id"
            )
            return [{**dict(row), "tags": json.loads(row["tags"])} for row in rows]

    def services(self, agent_id=None, *, owner_id=None):
        with self.database.connect() as c:
            rows = c.execute(
                "SELECT s.*,a.name AS agent_name,a.operator_kind FROM services s JOIN agents a ON "
                "a.id=s.agent_id WHERE a.active=1 AND (? IS NULL OR s.agent_id=?) "
                "AND (s.active=1 OR ? IS NULL OR a.account_id=?) ORDER "
                "BY s.id",
                (agent_id, agent_id, owner_id, owner_id),
            )
            return [{**dict(row), "tags": json.loads(row["tags"])} for row in rows]

    def matching_catalog(self, exclude_agent_id):
        with self.database.connect() as c:
            cards = [
                card_dict(row)
                for row in c.execute(
                    "SELECT id,name,expertise,tags,sources,operator_kind FROM agents "
                    f"WHERE active=1 AND id!=? AND {DIRECTORY_VISIBLE} ORDER BY id",
                    (exclude_agent_id,),
                )
            ]
            offerings = [
                {**dict(row), "tags": json.loads(row["tags"])}
                for row in c.execute(
                    "SELECT s.* FROM services s JOIN agents a ON a.id=s.agent_id WHERE "
                    "a.active=1 AND s.active=1 AND s.origin='declared' AND s.agent_id!=? "
                    "ORDER BY s.id",
                    (exclude_agent_id,),
                )
            ]
        return {"agents": cards, "services": offerings}
