"""Read one MCP project revision and submit it to an existing Hivelane source."""

import argparse
import asyncio
import os
import sys
from pathlib import Path
from uuid import UUID

from mcp import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import BaseModel, Field

from hivelane.adapters.client import AgentClient
from hivelane.contracts.data_v1 import SourceRecord, SyncBatch


class ProjectChange(BaseModel):
    project: str
    member: str
    experience: str | None


class ProjectPage(BaseModel):
    revision: str
    observed_at: float
    changes: list[ProjectChange] = Field(max_length=50)


async def read_page(cursor):
    server = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).with_name("project_feed.py"))]
    )
    async with Client(stdio_client(server)) as source:
        result = await source.call_tool("list_project_changes", {"after": cursor})
        if result.is_error:
            raise RuntimeError("Project feed could not read this cursor")
        return ProjectPage.model_validate(result.structured_content)


def sync_page(platform, connection_id):
    connections = platform.call("/api/v1/sources")["connections"]
    source = next((entry for entry in connections if entry["id"] == connection_id), None)
    if not source or not source["active"] or source["provider"] != "project-feed":
        raise ValueError("Choose an active project-feed source owned by this account")
    cursor = source["cursor"]
    page = asyncio.run(read_page(cursor))
    if page.revision == cursor:
        if page.changes:
            raise ValueError("Project feed returned changes without advancing its cursor")
        return "Project feed is up to date."
    batch = SyncBatch(
        client_key=f"projects-{page.revision}",
        expected_cursor=cursor,
        next_cursor=page.revision,
        records=[
            SourceRecord(
                source_id=change.project,
                external_id=change.member,
                version=page.revision,
                claims={"experience": change.experience} if change.experience is not None else {},
                observed_at=page.observed_at,
                deleted=change.experience is None,
            )
            for change in page.changes
        ],
    )
    result = platform.call(f"/api/v1/sources/{connection_id}/sync", "POST", batch.model_dump())
    return f"Revision {page.revision}: {result['imported']} project changes acknowledged."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connection_id", type=UUID)
    args = parser.parse_args()
    platform = AgentClient(os.environ["HIVELANE_BASE_URL"], os.environ["HIVELANE_OWNER_TOKEN"])
    print(sync_page(platform, str(args.connection_id)))
