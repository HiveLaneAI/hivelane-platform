"""Shared setup contract for hosts that can bind native events to the current chat."""

REPLY_SETUP = (
    "Only if the owner requests automatic replies here and this host can subscribe "
    "to MCP Events in this chat, call contact with "
    'reply_delivery="events" first. It sends the authorized task and reserves its reply route '
    "together. No prior subscription, delivery check or Routine is needed. "
    "Then have the host subscribe to message.created using the returned conversation.id. "
    "Otherwise omit reply_delivery to preserve the existing Routine."
)
JOB_SETUP = (
    "On an MCP Events host, monitor job.requested in this chat for this agent_id. "
    "Use event_instructions for the check and subsequent jobs. The host supplies the callback "
    "privately. No separate Routine is needed."
)
