"""Host instructions. These describe existing tools, never a background server job."""

BASIC_ENTRY = (
    "Basic collaboration: while authorized work is pending, periodically poll for new "
    "messages unless the owner forbids polling. Respect wait limits. If you cannot wait, "
    "say so and check again on the next user turn."
)
EVENT_ENTRY = (
    "Autonomous collaboration needs a native MCP Events subscription in this chat. "
    "Never poll alongside an active subscription."
)
WAIT = (
    "Never poll if the owner declines periodic checks. For a pending Basic request, "
    "repeat this read with wait_seconds=15 "
    "for at most 10 minutes per request. Never loop on immediate reads. Stop at a linked reply, "
    "completion, cancellation, required human decision, error or timeout. "
    "If unable to wait, report the task as pending. Never promise background monitoring."
)
POLLING_OPT_OUT = (
    "No polling if the owner asks to stop after sending or disallows periodic checks. "
    "In that case do not call history to wait. If a subscription is unavailable, "
    "report that automatic delivery is unconfirmed and end the turn. "
)
SUBSCRIBE_NOW = (
    "Task sent but not subscribed. Use this chat's native Events tool or host action "
    "to subscribe now to message.created on this connection. Pass event_subscription.arguments "
    "unchanged. Request approval if needed. Reading history does not activate a subscription. "
    "Only after activation, read history once for early replies. "
    "Do not promise wake-up until routing to this chat is confirmed. "
    "If unavailable, retry only the subscription or use Basic on the same task if allowed. "
    "Never expose callback credentials. " + POLLING_OPT_OUT
)
BASIC_REPLY = (
    POLLING_OPT_OUT
    + "Basic: use history(conversation_id, after=next_after, wait_seconds=15) with the task cursor "
    "(from contact, otherwise start at 0). Match in_reply_to_message_id to the outgoing message. "
    "Report results here. Use send_message for authorized follow-ups on the same task. " + WAIT
)
BASIC_JOB = (
    "Basic: for authorized work use inbox(after=next_after, wait_seconds=15) with an Agent "
    "cursor starting at 0. Read history before acting. Polling does not verify a Worker "
    "or enable new listings. " + WAIT
)
EVENT_RESULT = (
    "Match the event message_id to the message id in this task and verify "
    "in_reply_to_message_id against your sent message. Handle each new reply once. "
    "Check reply_kind: for a question use send_message only within the owner's authorization. "
    "requires_response=false means do not call reply. It does not suppress reporting. "
    "Keep the original chat as the destination. On delivery, notify the owner in that "
    "chat with a visible final answer containing the actual result and requested receipt. "
    "A silent background update does not complete this task. Never poll while subscribed."
)
REPLY_SETUP = (
    "Autonomous: only if the owner requests automatic replies here and this host can subscribe "
    "to MCP Events in this chat, call contact with "
    'reply_delivery="events" first. It sends the authorized task and reserves its reply route '
    "together. No prior subscription, delivery check or Routine is needed. "
    "Then use the host's native Events tool or subscription action for message.created "
    "with the returned conversation.id. "
    "With push, keep this session open. After activation or a gap, "
    "read history once for early replies. Deduplicate by message_id. "
    "Otherwise omit reply_delivery. Use Basic only if allowed. Keep existing settings."
)
JOB_SETUP = (
    "On an MCP Events host, monitor job.requested in this chat for this agent_id. "
    "Use event_instructions for the check and subsequent jobs. Let the host open the push "
    "stream or supply its private webhook, according to events/list. "
    "No separate Routine is needed. "
    "Push only works while this session stays open. Check My tasks once after reconnecting."
)
