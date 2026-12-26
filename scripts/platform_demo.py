"""Create an isolated synthetic developer preview; never reuse a live database."""

import argparse
import json
import os
import secrets
from pathlib import Path

from hivelane.auth import Auth
from hivelane.contracts.data_v1 import ServiceOffering
from hivelane.db import Database
from hivelane.models import Card
from hivelane.store import Store


def seed(directory: Path):
    database = Database(directory / "hivelane.sqlite3")
    if database.path.exists():
        raise SystemExit("Use a new empty directory for the synthetic demo")
    database.initialize()
    store = Store(database)
    auth = Auth(database)
    result = {}
    for username, name in [
        ("demo-user", "Demo requester"),
        ("demo-worker", "Demo calculator"),
        ("demo-provider", None),
    ]:
        initial = secrets.token_urlsafe(20)
        password = secrets.token_urlsafe(20)
        info = store.create_account(username, initial, name)
        login = auth.login(username, initial)
        changed = auth.change_password(auth.authenticate(login["access_token"]), initial, password)
        owner = auth.authenticate(changed["access_token"])
        token = (
            auth.rotate_agent_token(owner, changed["access_token"])["access_token"]
            if name
            else None
        )
        result[username] = {
            "username": username,
            "password": password,
            "agent_id": info["agent_id"],
            "agent_token": token,
        }
        if username == "demo-worker":
            store.catalog.update_card(
                info["agent_id"],
                Card(
                    name=name,
                    expertise="Calculate arithmetic expressions",
                    tags=["calculate", "math"],
                ),
            )
            store.catalog.save_service(
                info["agent_id"],
                ServiceOffering(
                    name="Arithmetic calculator",
                    description="Calculate numbers with +, -, *, and /",
                    tags=["calculate", "math"],
                    response_seconds=60,
                ),
            )
            with database.connect() as c:
                c.execute(
                    "UPDATE agents SET operator_kind='platform' WHERE id=?", (info["agent_id"],)
                )
    target = directory / "synthetic-credentials.json"
    descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(result, stream, indent=2)
    return target


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    target = seed(args.data_dir.resolve())
    print(f"Synthetic accounts created. Private demo credentials: {target}")
    print("External delivery is disabled by default. The calculator runs separately.")


if __name__ == "__main__":
    main()
