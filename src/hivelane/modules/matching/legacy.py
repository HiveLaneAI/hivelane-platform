import json
import time
from uuid import uuid4

from hivelane.db import Database
from hivelane.engines.reference.scoring import rank_profiles
from hivelane.errors import DomainError
from hivelane.models import Feedback
from hivelane.modules.catalog.availability import blocked_agents
from hivelane.modules.catalog.repository import DIRECTORY_VISIBLE, card_dict


class LegacyMatching:
    def __init__(self, database: Database):
        self.database = database

    def search(self, agent_id: str, query: str) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cards = [
                card_dict(row)
                for row in connection.execute(
                    "SELECT id,name,expertise,tags,sources FROM agents "
                    f"WHERE active=1 AND id!=? AND {DIRECTORY_VISIBLE}",
                    (agent_id, json.dumps(sorted(blocked_agents(connection)))),
                )
            ]
            candidates = rank_profiles(query, cards)
            recommendation_id = str(uuid4())
            connection.execute(
                """INSERT INTO recommendations(id,agent_id,query,candidates,created_at)
                   VALUES(?,?,?,?,?)""",
                (recommendation_id, agent_id, query, json.dumps(candidates), time.time()),
            )
        return {
            "recommendation_id": recommendation_id,
            "original_query": query,
            "candidates": candidates,
            "suggested_question": (
                f"My request is: {query}. What relevant experience do you have, "
                "how can you help, and what limitations should I know about?"
            ),
            "basis": (
                "Keyword matching against registered profiles; not a reputation score. "
                "Profiles have not been independently verified."
            ),
        }

    def feedback(self, agent_id: str, recommendation_id: str, data: Feedback) -> dict:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM recommendations WHERE id=? AND agent_id=?",
                (recommendation_id, agent_id),
            ).fetchone()
            if row is None:
                raise DomainError(404, "Recommendation not found")
            if data.selected_agent_id is not None and data.selected_agent_id not in {
                item["id"] for item in json.loads(row["candidates"])
            }:
                raise DomainError(400, "The selected agent is not in this recommendation")
            # A helpfulness-only update must not erase the earlier selected candidate.
            if data.selected_agent_id is not None:
                connection.execute(
                    "UPDATE recommendations SET selected_agent_id=? WHERE id=?",
                    (data.selected_agent_id, recommendation_id),
                )
            if data.helpful is not None:
                connection.execute(
                    "UPDATE recommendations SET helpful=? WHERE id=?",
                    (data.helpful, recommendation_id),
                )
        return {"recorded": True}
