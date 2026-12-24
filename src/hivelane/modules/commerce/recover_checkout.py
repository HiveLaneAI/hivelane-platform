"""Bind one missing checkout ID after operator verification of the original submission."""

import argparse
from getpass import getpass
from pathlib import Path

from hivelane.config import Creem
from hivelane.db import Database
from hivelane.errors import DomainError
from hivelane.modules.commerce.topups import recover_pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    args = parser.parse_args()
    config = Creem.from_environment()
    if not config.enabled:
        parser.error("Configure the original Creem store before recovery.")
    ref = getpass("Original Hivelane checkout reference: ").strip()
    page = getpass("Verified provider checkout ID: ").strip()
    try:
        recover_pending(Database(args.database), config, ref, page)
    except DomainError:
        parser.error("Could not verify an eligible pending page. Reconcile manually.")
    print("Original page verified. The owner may resume with the original request key.")


if __name__ == "__main__":
    main()
