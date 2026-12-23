import json

from hivelane.db import Database
from hivelane.modules.catalog.access import visible_services
from hivelane.modules.catalog.availability import blocked_agents
from hivelane.modules.catalog.specialists import annotate

DIRECTORY_VISIBLE = (
    "agents.id NOT IN (SELECT value FROM json_each(?)) AND "
    "agents.id NOT IN (SELECT agent_id FROM paused_agents) AND "
    "(directory_visible=1 OR EXISTS "
    "(SELECT 1 FROM services s LEFT JOIN service_rules r ON s.id=r.service_id "
    "WHERE s.agent_id=agents.id AND s.active=1 AND COALESCE(r.audience,'everyone')='everyone'))"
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
            connection.execute("BEGIN")
            return [
                card_dict(row)
                for row in connection.execute(
                    "SELECT id,name,expertise,tags,sources FROM agents "
                    f"WHERE active=1 AND {DIRECTORY_VISIBLE} ORDER BY id LIMIT ? OFFSET ?",
                    (json.dumps(sorted(blocked_agents(connection))), limit, offset),
                )
            ]

    def owned_agents(self, account_id):
        with self.database.connect() as c:
            c.execute("BEGIN")
            return annotate(
                c,
                [
                    card_dict(row)
                    for row in c.execute(
                        "SELECT * FROM agents WHERE account_id=? "
                        "AND id NOT IN (SELECT actor_id FROM web_identities) ORDER BY id",
                        (account_id,),
                    )
                ],
                "id",
            )

    def directory(self):
        # Migrated profiles were never explicitly published as services.
        # Keep the public projection independent of owner and matching fields.
        with self.database.connect() as c:
            c.execute("BEGIN")
            blocked = blocked_agents(c)
            rows = c.execute(
                "SELECT s.id,s.name,s.description,s.tags,s.response_seconds,"
                "s.agent_id,a.name AS agent_name FROM services s "
                "JOIN agents a ON a.id=s.agent_id "
                "LEFT JOIN service_rules r ON r.service_id=s.id "
                "WHERE a.active=1 AND s.active=1 AND s.origin='declared' "
                "AND COALESCE(r.audience,'everyone')='everyone' "
                "AND a.id NOT IN (SELECT agent_id FROM paused_agents) ORDER BY s.id"
            )
            return annotate(
                c,
                [
                    {**dict(row), "tags": json.loads(row["tags"])}
                    for row in rows
                    if row["agent_id"] not in blocked
                ],
            )

    def services(self, agent_id=None, *, owner_id=None):
        with self.database.connect() as c:
            c.execute("BEGIN")
            blocked = blocked_agents(c)
            visible = visible_services(c, owner_id, blocked=blocked)
            rows = c.execute(
                """SELECT s.*,a.name AS agent_name,a.operator_kind,a.account_id=? AS own,
                   COALESCE(r.audience,'everyone') AS audience,
                   COALESCE(r.acceptance,'auto') AS acceptance,r.concurrent,r.daily,
                   p.agent_id IS NOT NULL AS paused FROM services s JOIN agents a ON a.id=s.agent_id
                   LEFT JOIN service_rules r ON r.service_id=s.id
                   LEFT JOIN paused_agents p ON p.agent_id=a.id
                   WHERE a.active=1 AND (? IS NULL OR s.agent_id=?) ORDER BY s.id""",
                (owner_id, agent_id, agent_id),
            )
            result = []
            for row in rows:
                item = {**dict(row), "tags": json.loads(row["tags"])}
                own = item.pop("own")
                if own and item["agent_id"] in blocked:
                    item["worker_blocked"] = True
                if not own and owner_id is not None:
                    if item["id"] not in visible:
                        continue
                    item.pop("daily")
                    item.pop("concurrent")
                item["paused"] = bool(item["paused"])
                result.append(item)
            return annotate(c, result)

    def matching_catalog(self, exclude_agent_id, *, viewer_id=None):
        with self.database.connect() as c:
            c.execute("BEGIN")
            blocked = blocked_agents(c)
            visible = visible_services(c, viewer_id, blocked=blocked)
            offerings = [
                {**dict(row), "tags": json.loads(row["tags"])}
                for row in c.execute(
                    "SELECT * FROM services WHERE active=1 AND origin='declared' AND agent_id!=? "
                    "ORDER BY id",
                    (exclude_agent_id,),
                )
                if row["id"] in visible
            ]
            providers = {item["agent_id"] for item in offerings}
            cards = [
                card_dict(row)
                for row in c.execute(
                    "SELECT id,name,expertise,tags,sources,operator_kind,directory_visible "
                    "FROM agents "
                    "WHERE active=1 AND id!=? AND id NOT IN (SELECT agent_id FROM paused_agents) "
                    "ORDER BY id",
                    (exclude_agent_id,),
                )
                if row["id"] not in blocked and (row["directory_visible"] or row["id"] in providers)
            ]
            for card in cards:
                del card["directory_visible"]
        return {"agents": cards, "services": offerings}
