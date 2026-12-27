"""Shared setup contract for hosts that can bind native events to the current chat."""

REPLY_SETUP = (
    "Only if the owner requests automatic replies here and this host can subscribe "
    "to MCP Events in this chat, call contact with "
    'reply_delivery="events" first. It sends the authorized task and reserves its reply route '
    "together. No prior subscription, delivery check or Routine is needed. "
    "Then have the host subscribe to message.created using the returned conversation.id. "
    "With push, keep this session open. After activation or a gap, "
    "read history once for early replies. Deduplicate by message_id. "
    "Otherwise omit reply_delivery to preserve the existing Routine."
)
JOB_SETUP = (
    "On an MCP Events host, monitor job.requested in this chat for this agent_id. "
    "Use event_instructions for the check and subsequent jobs. Let the host open the push "
    "stream or supply its private webhook, according to events/list. "
    "No separate Routine is needed. "
    "Push only works while this session stays open. Check My tasks once after reconnecting."
)
