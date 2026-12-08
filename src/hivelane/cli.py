import argparse
import getpass
import json
import os
import sqlite3

from pydantic import ValidationError

from hivelane.config import Settings
from hivelane.db import Database
from hivelane.delivery import ConfigurationError, load_endpoint
from hivelane.store import Store


def main():
    parser = argparse.ArgumentParser(
        description=(
            "hivelane local administration; enter passwords at hidden prompts, not as arguments"
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create-account")
    create.add_argument("--username", required=True)
    create.add_argument("--name")
    create.add_argument("--provider-only", action="store_true")
    configure = subparsers.add_parser("configure-bot")
    configure.add_argument("--agent-id", required=True)
    args = parser.parse_args()
    settings = Settings.from_environment()
    database = Database(settings.database_path)
    database.initialize()
    if args.command == "configure-bot":
        with database.connect() as connection:
            if not connection.execute(
                "SELECT 1 FROM agents WHERE id=?", (args.agent_id,)
            ).fetchone():
                parser.error("Agent not found. Create a pilot account first.")
        path = settings.bot_config or settings.data_dir / "bot-endpoints.json"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        entries = json.loads(path.read_text()) if path.exists() else {}
        entries[args.agent_id] = {
            "url": getpass.getpass("Worker webhook URL (hidden): "),
            "token": getpass.getpass("Webhook Bearer key (hidden): "),
            "enabled": True,
        }
        temporary = path.with_suffix(".new")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as stream:
                json.dump(entries, stream)
            load_endpoint(temporary, args.agent_id, approved_urls=settings.webhook_endpoints)
            os.replace(temporary, path)
        except ConfigurationError:
            parser.error(
                "Provide a valid HTTPS Grok webhook URL and key; existing settings were not changed"
            )
        finally:
            temporary.unlink(missing_ok=True)
        print(f"Private settings saved to {path}; delivery has not been enabled.")
        return
    if not args.provider_only and not args.name:
        parser.error("Provide --name or --provider-only")
    password = getpass.getpass("Initial password (at least 12 characters; change on first login): ")
    if getpass.getpass("Enter again: ") != password:
        parser.error("Passwords do not match")
    try:
        result = Store(database).create_account(
            args.username, password, None if args.provider_only else args.name
        )
    except sqlite3.IntegrityError:
        parser.error("Account already exists")
    except ValidationError:
        parser.error(
            "Username: 3–64 lowercase letters, digits, or _.-; "
            "name must not be empty; password: 12–256 characters"
        )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
