"""One bounded wait per MCP read, with no persistent task or open transaction."""

from asyncio import sleep
from typing import Annotated

from pydantic import Field

WaitSeconds = Annotated[int, Field(strict=True, ge=0, le=15)]


async def read_page(call, path, wait_seconds, *, pending=None):
    page = await call(path)
    if wait_seconds and (pending(page) if pending else not page["messages"]):
        # Return ready data immediately. Re-enter the authenticated API after the
        # pause so that revocation and visibility are checked again on delivery.
        await sleep(wait_seconds)
        page = await call(path)
    return page
