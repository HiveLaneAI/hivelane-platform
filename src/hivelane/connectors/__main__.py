"""List enabled MCP source modules or synchronize an existing source connection."""

import argparse
import os
from uuid import UUID

from hivelane.connectors.registry import selected_connectors
from hivelane.connectors.runner import sync_from_environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List enabled provider names")
    sync = commands.add_parser("sync", help="Sync one page for an owned connection")
    sync.add_argument("connection_id", type=UUID)
    args = parser.parse_args()
    if args.command == "list":
        for name in sorted(selected_connectors(os.environ.get("HIVELANE_SOURCE_CONNECTORS"))):
            print(name)
        return
    print(sync_from_environment(str(args.connection_id)))


if __name__ == "__main__":
    main()
