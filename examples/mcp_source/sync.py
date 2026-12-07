"""Compatibility entry point for the project-feed walkthrough."""

import argparse
from uuid import UUID

from hivelane.connectors.runner import sync_from_environment

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connection_id", type=UUID)
    args = parser.parse_args()
    print(sync_from_environment(str(args.connection_id), expected_provider="project-feed"))
