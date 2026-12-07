"""Operational command for adopting pre-existing Google contact imports."""

import argparse

from hivelane.adapters.google_people import GooglePeople
from hivelane.config import Settings
from hivelane.connectors.google_contacts import GoogleContactSync
from hivelane.infrastructure.database import Database

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Adopt the current live one-time contact imports.")
    parser.add_argument("--adopt-live-imports", action="store_true", required=True)
    parser.parse_args()
    settings = Settings.from_environment()
    database = Database(settings.database_path)
    database.check()
    GoogleContactSync(database, GooglePeople(settings)).initialize(adopt_legacy=True)
