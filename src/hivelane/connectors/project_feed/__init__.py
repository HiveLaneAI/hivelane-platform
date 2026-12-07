"""Read one revision from the synthetic project directory over stdio MCP."""

import asyncio
import sys
from importlib.util import find_spec
from pathlib import Path

from pydantic import BaseModel, Field

from hivelane.contracts.data_v1 import SourceRecord, SyncBatch

connector_id = "project-feed-v1"
display_name = "Project feed"
description = "Sample project updates from the reference MCP connector."
available = find_spec("mcp") is not None


class ProjectChange(BaseModel):
    project: str
    member: str
    experience: str | None


class ProjectPage(BaseModel):
    revision: str
    observed_at: float
    changes: list[ProjectChange] = Field(max_length=50)


async def read_page(cursor):
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters, stdio_client

    server = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).with_name("feed.py"))]
    )
    async with Client(stdio_client(server)) as source:
        result = await source.call_tool("list_project_changes", {"after": cursor})
        if result.is_error:
            raise RuntimeError("Project feed could not read this cursor")
        return ProjectPage.model_validate(result.structured_content)


def sync(connection_id: str, cursor: str | None) -> SyncBatch | None:
    page = asyncio.run(read_page(cursor))
    if page.revision == cursor:
        if page.changes:
            raise ValueError("Project feed returned changes without advancing its cursor")
        return None
    return SyncBatch(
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
