"""Claude Code cloud Routine API. A fire starts a new session, even on retries."""

import json
import re
import time
from email.utils import parsedate_to_datetime

TRIGGER = re.compile(
    r"https://api\.anthropic\.com/v1/claude_code/routines/trig_[A-Za-z0-9_-]+/fire"
)
VERSION = "2026-10-21"


def trigger_body(payload: dict) -> dict:
    # Only text reaches the Routine. Its saved prompt must verify these references
    # against the authorized MCP inbox before fetching any customer data.
    event = {
        key: payload[key]
        for key in ("conversation_id", "request_id", "message_id", "requires_response")
    }
    return {"text": json.dumps(event, separators=(",", ":"))}


class RateLimited(Exception):
    """Pass the earliest retry time to the durable queue without retaining headers."""

    def __init__(self, retry_after: str | None):
        super().__init__()
        self.retry_at = 0.0
        value = (retry_after or "").strip()
        if value.isascii() and value.isdecimal():
            # Dates beyond the full queue lifetime are treated as terminal.
            seconds = value.lstrip("0") or "0"
            self.retry_at = time.time() + int(seconds) if len(seconds) <= 9 else float("inf")
        elif value:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is not None:
                    self.retry_at = date.timestamp()
            except (ValueError, TypeError, OverflowError, OSError):
                pass  # The queue still enforces exponential backoff.
