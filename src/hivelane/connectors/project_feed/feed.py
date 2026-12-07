"""A read-only MCP feed of fictional project experience with two revisions."""

from typing import Any

from mcp.server import MCPServer

server = MCPServer("Example project feed")


@server.tool(structured_output=True)
def list_project_changes(after: str | None = None) -> dict[str, Any]:
    """Read one revision after the cursor. Removed projects have a null experience."""
    if after is None:
        return {
            "revision": "1",
            "observed_at": 1700000000,
            "changes": [
                {"project": "atlas", "member": "river", "experience": "Mapped local footpaths"},
                {"project": "beacon", "member": "sky", "experience": "Tested accessibility"},
                {"project": "cedar", "member": "fern", "experience": "Designed a community garden"},
            ],
        }
    if after == "1":
        return {
            "revision": "2",
            "observed_at": 1700086400,
            "changes": [
                {"project": "atlas", "member": "river", "experience": "Published a trail map"},
                {"project": "beacon", "member": "sky", "experience": None},
            ],
        }
    if after == "2":
        return {"revision": "2", "observed_at": 1700086400, "changes": []}
    raise ValueError("Unknown project feed cursor")


if __name__ == "__main__":
    server.run()
