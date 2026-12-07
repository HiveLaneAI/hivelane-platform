"""Sync a fictional MCP project feed and check the Indexer's view after each change."""

import subprocess
import sys
import tempfile
from pathlib import Path

from release_rehearsal import ROOT, local_platform


def run_demo(directory):
    with local_platform(directory) as (api, accounts, base_url, env):
        account = accounts["demo-user"]
        login = {"username": account["username"], "password": account["password"]}
        owner = api("/api/auth/login", body=login)["access_token"]
        source = api(
            "/api/v1/sources", owner, {"provider": "project-feed", "namespace": "demo-projects"}
        )
        source_id = source["id"]

        def sync():
            subprocess.run(
                [sys.executable, str(ROOT / "examples/mcp_source/sync.py"), source_id],
                check=True,
                timeout=30,
                env=env | {"HIVELANE_BASE_URL": base_url, "HIVELANE_OWNER_TOKEN": owner},
            )

        def verify_view(expected):
            view = api("/api/v1/data/views/reference", account["agent_token"])
            records = view["evidence"]
            if sorted(row["claims"]["experience"] for row in records) != sorted(expected):
                raise RuntimeError(
                    "The Indexer's project experience differs from the expected feed"
                )
            if any("external_identity" in row or "relations" in row for row in records):
                raise RuntimeError("The Indexer received fields outside the claims grant")

        sync()
        verify_view([])
        print("Before the owner grants access: 0 visible projects.", flush=True)
        api(
            "/api/v1/grants",
            owner,
            {"connection_id": source_id, "engine_id": "reference", "fields": ["claims"]},
        )
        verify_view(
            ["Mapped local footpaths", "Tested accessibility", "Designed a community garden"]
        )
        print("After granting claims: 3 visible projects.", flush=True)
        sync()
        current = ["Published a trail map", "Designed a community garden"]
        verify_view(current)
        print("After one update and one deletion: 2 visible projects.", flush=True)
        sync()
        verify_view(current)

        grants = api("/api/v1/grants", owner)["grants"]
        grant = next(g for g in grants if g["connection_id"] == source_id)
        api("/api/v1/grants/" + grant["id"], owner, method="DELETE")
        verify_view([])
        print("After revoking the grant: 0 visible projects.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="hivelane-source-") as directory:
        run_demo(Path(directory))
