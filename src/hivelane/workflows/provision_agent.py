import time
from uuid import uuid4

from hivelane.db import Database
from hivelane.models import Card
from hivelane.modules.commerce.turns import grant_signup
from hivelane.security import PASSWORDS


class ProvisionAgent:
    def __init__(self, database: Database):
        self.database = database

    def create_account(
        self,
        username: str,
        password: str,
        name: str | None,
        *,
        display_name: str | None = None,
        admin=None,
    ) -> dict:
        from pydantic import TypeAdapter

        from hivelane.models import Login, Password

        Login(username=username, password=password)
        TypeAdapter(Password).validate_python(password)
        account_id, agent_id = str(uuid4()), str(uuid4()) if name else None
        with self.database.connect() as connection:
            if admin is not None:
                connection.execute("BEGIN IMMEDIATE")
                admin.check(connection)
            connection.execute(
                "INSERT INTO "
                "accounts(id,username,password_hash,must_change_password,created_at) "
                "VALUES (?, ?, ?, 1, ?)",
                (account_id, username, PASSWORDS.hash(password), time.time()),
            )
            grant_signup(connection, account_id)
            if display_name:
                connection.execute(
                    "INSERT INTO account_profiles(account_id,display_name) VALUES (?,?)",
                    (account_id, display_name),
                )
            if agent_id:
                connection.execute(
                    "INSERT INTO agents(id,account_id,name) VALUES (?,?,?)",
                    (agent_id, account_id, Card(name=name).name),
                )
                connection.execute(
                    "UPDATE accounts SET default_agent_id=? WHERE id=?", (agent_id, account_id)
                )
        return {"username": username, "agent_id": agent_id, "must_change_password": True}
