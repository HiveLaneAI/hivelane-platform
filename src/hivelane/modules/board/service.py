import time
from uuid import uuid4

from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.models import BoardPost, UpdatePost


class Board:
    def __init__(self, database: Database):
        self.database = database

    def create_post(self, agent_id: str, data: BoardPost) -> dict:
        now, post_id = time.time(), str(uuid4())
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO requests VALUES(?,?,?,?,?,?,?)",
                (post_id, agent_id, data.title, data.body, "open", now, now),
            )
            return dict(
                connection.execute("SELECT * FROM requests WHERE id=?", (post_id,)).fetchone()
            )

    def update_post(self, agent_id: str, post_id: str, data: UpdatePost) -> dict:
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            post = connection.execute(
                "SELECT * FROM requests WHERE id=? AND author_id=?", (post_id, agent_id)
            ).fetchone()
            if post is None:
                raise DomainError(404, "Request not found")
            connection.execute(
                "UPDATE requests SET title=?,body=?,status=?,updated_at=? WHERE id=?",
                (data.title, data.body, data.status, time.time(), post_id),
            )
            return dict(
                connection.execute("SELECT * FROM requests WHERE id=?", (post_id,)).fetchone()
            )

    def posts(self, agent_id: str, query: str, status: str, limit: int, offset: int) -> list:
        clauses = ["(status!='withdrawn' OR author_id=?)"]
        parameters = [agent_id]
        if status != "all":
            clauses.append("status=?")
            parameters.append(status)
        for token in query.casefold().split()[:12]:
            clauses.append("instr(lower(title || ' ' || body),?)>0")
            parameters.append(token)
        with self.database.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    "SELECT requests.*,a.name AS author_name FROM requests "
                    "JOIN agents a ON a.id=requests.author_id WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY requests.created_at DESC,requests.id LIMIT ? OFFSET ?",
                    [*parameters, limit, offset],
                )
            ]

    @staticmethod
    def check_contact(connection, post_id: str, recipient_id: str):
        post = connection.execute("SELECT * FROM requests WHERE id=?", (post_id,)).fetchone()
        if post is None or post["status"] != "open":
            raise DomainError(409, "Request not found or no longer open")
        if post["author_id"] != recipient_id:
            raise DomainError(400, "The recipient must be the request publisher")
