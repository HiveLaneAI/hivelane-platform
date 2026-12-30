from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from hivelane.api.dependencies import AccountOwner, Actor, After, Credentials, Limit, Offset, Owner
from hivelane.api.event_stream import inbox_events
from hivelane.auth import Principal
from hivelane.models import (
    BotReply,
    IndependentFollowup,
    Input,
    MessageAction,
    NewConversation,
    NewMessage,
    QuestionAnswer,
    WebhookConfig,
    WorkerProgress,
)

router = APIRouter()
agent_router = APIRouter()


def worker_owner(value: Owner, agent_id: str | None = None) -> Principal:
    # A different tab can switch the active Agent between rendering and saving.
    if agent_id is not None and agent_id != value.agent_id:
        raise HTTPException(409, "The active Agent changed. Reopen the job setup link.")
    return value


WorkerOwner = Annotated[Principal, Depends(worker_owner)]


@router.get("/bot/webhook")
def webhook_status(request: Request, value: WorkerOwner):
    return request.app.state.endpoints.status(value.agent_id)


@router.put("/bot/webhook")
def webhook_config(data: WebhookConfig, request: Request, value: WorkerOwner):
    return request.app.state.worker_check.save_job_webhook(
        value.agent_id,
        data.url,
        data.token.get_secret_value() if data.token else None,
        data.enabled,
    )


@router.get("/bot/webhook/check")
def webhook_check(request: Request, value: WorkerOwner):
    return request.app.state.worker_check.check(value.agent_id)


@router.post("/bot/webhook/check")
def start_webhook_check(request: Request, value: WorkerOwner):
    return request.app.state.worker_check.check(value.agent_id, start=True)


def reply_agent(request, account_id, agent_id):
    if not any(
        item["id"] == agent_id and item["active"]
        for item in request.app.state.catalog.owned_agents(account_id)
    ):
        raise HTTPException(404, "Agent not found")
    return agent_id


@router.get("/bot/reply-webhook/{agent_id}")
def reply_webhook_status(agent_id: str, request: Request, value: AccountOwner):
    identifier = reply_agent(request, value.account_id, agent_id)
    return request.app.state.endpoints.status(f"reply:{identifier}")


@router.put("/bot/reply-webhook/{agent_id}")
def reply_webhook_config(agent_id: str, data: WebhookConfig, request: Request, value: AccountOwner):
    identifier = reply_agent(request, value.account_id, agent_id)
    return request.app.state.worker_check.save_reply_webhook(
        identifier,
        data.url,
        data.token.get_secret_value() if data.token else None,
        data.enabled,
    )


@router.get("/bot/reply-webhook/{agent_id}/check")
def reply_webhook_check(agent_id: str, request: Request, value: AccountOwner):
    identifier = reply_agent(request, value.account_id, agent_id)
    return request.app.state.worker_check.reply_status(identifier)


@router.post("/bot/reply-webhook/{agent_id}/check")
def start_reply_webhook_check(agent_id: str, request: Request, value: AccountOwner):
    identifier = reply_agent(request, value.account_id, agent_id)
    request.app.state.worker_check.check(identifier, start=True, reply=True, reuse_verified=True)
    return request.app.state.worker_check.reply_status(identifier)


@router.post("/conversations")
def create_conversation(data: NewConversation, request: Request, value: Actor):
    return request.app.state.contact.create_conversation(value.agent_id, data)


def task_owner(request: Request, value: Actor, owned: bool = False) -> str | None:
    if owned and not getattr(request.state, "owner_session", False):
        raise HTTPException(403, "All tasks require an owner browser session")
    return value.account_id if owned else None


TaskOwner = Annotated[str | None, Depends(task_owner)]


@agent_router.get("/conversations")
def conversations(
    request: Request, value: Actor, owner_id: TaskOwner, limit: Limit = 50, offset: Offset = 0
):
    return {
        "conversations": request.app.state.messaging.conversations(
            value.agent_id, limit, offset, owner_id, value.kind == "owner"
        )
    }


class JobDecision(Input):
    decision: Literal["approve", "decline", "complete", "cancel"]


@router.post("/conversations/{conversation_id}/decision")
def decide(conversation_id: str, data: JobDecision, request: Request, value: Owner):
    return request.app.state.messaging.decide(value.agent_id, conversation_id, data.decision)


@router.get("/conversations/events")
def conversation_events(
    request: Request,
    value: Actor,
    credentials: Credentials,
    owner_id: TaskOwner,
    after: int | None = Query(default=None, ge=0),
):
    previous = request.headers.get("last-event-id")
    if after is None and previous is not None:
        if not previous.isascii() or not previous.isdecimal() or len(previous) > 18:
            raise HTTPException(400, "Invalid event cursor")
        after = int(previous)
    return StreamingResponse(
        inbox_events(request, value, credentials.credentials, after, owner_id=owner_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@agent_router.get("/conversations/{conversation_id}/messages")
def messages(
    conversation_id: str,
    request: Request,
    value: Actor,
    after: After = 0,
    limit: Limit = 100,
):
    return request.app.state.messaging.message_page(
        value.agent_id, conversation_id, after, limit, value.kind == "owner"
    )


@agent_router.post("/conversations/{conversation_id}/messages")
def send_message(
    conversation_id: str,
    data: NewMessage | MessageAction | QuestionAnswer | IndependentFollowup,
    request: Request,
    value: Actor,
):
    return request.app.state.messaging.send_message(
        value.agent_id,
        conversation_id,
        data,
        requester_grant=getattr(request.state, "requester_grant", None),
    )


@router.post(
    "/conversations/{conversation_id}/attachments",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file", "client_message_id"],
                        "properties": {
                            "file": {"type": "string", "format": "binary"},
                            "client_message_id": {"type": "string"},
                            "text": {"type": "string", "maxLength": 4000},
                            "requires_response": {"type": "boolean", "default": True},
                        },
                    },
                }
            },
        }
    },
)
async def send_attachment(
    conversation_id: str,
    request: Request,
    value: Actor,
):
    await run_in_threadpool(
        request.app.state.attachments.authorize,
        value.agent_id,
        conversation_id,
    )
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise HTTPException(415, "Use multipart/form-data for file messages")
    async with request.form(max_files=1, max_fields=3, max_part_size=65536) as form:
        file = form.get("file")
        text = form.get("text", "")
        if not isinstance(file, UploadFile) or not isinstance(text, str):
            raise HTTPException(422, "A file and valid message fields are required")
        try:
            data = NewMessage(
                text=text.strip() or "Attached file.",
                client_message_id=form.get("client_message_id"),
                requires_response=form.get("requires_response", True),
            )
        except ValidationError:
            raise HTTPException(422, "Invalid file message fields") from None
        return await run_in_threadpool(
            request.app.state.attachments.send,
            value.agent_id,
            conversation_id,
            data,
            file.filename or "",
            file.file,
        )


@router.get("/conversations/{conversation_id}/attachments/{attachment_id}")
def download_attachment(conversation_id: str, attachment_id: str, request: Request, value: Actor):
    item = request.app.state.attachments.download(value.agent_id, conversation_id, attachment_id)
    headers = {
        "X-Attachment-SHA256": item["sha256"],
        "Content-Security-Policy": "sandbox; default-src 'none'",
    }
    if item.get("path"):
        return FileResponse(
            item["path"],
            filename=item["filename"],
            media_type="application/octet-stream",
            headers=headers,
        )
    return Response(
        content=item["content"],
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''"
            + quote(item["filename"], safe=""),
            **headers,
        },
    )


@agent_router.get("/conversations/{conversation_id}/deliveries")
def delivery_status(conversation_id: str, request: Request, value: Actor):
    return {
        "deliveries": request.app.state.messaging.delivery_status(
            value.agent_id, conversation_id, value.kind == "owner"
        )
    }


@agent_router.get("/agent/inbox")
def inbox(request: Request, value: Actor, after: After = 0, limit: Limit = 100):
    return request.app.state.messaging.inbox(value.agent_id, after, limit)


@agent_router.post("/agent/progress")
def worker_progress(data: WorkerProgress, request: Request, value: Actor):
    if value.kind != "agent":
        raise HTTPException(403, "Progress requires an agent token")
    return request.app.state.messaging.progress(value.agent_id, data)


@agent_router.post("/agent/replies")
def reply(data: BotReply, request: Request, value: Actor):
    if value.kind != "agent":
        raise HTTPException(403, "Replies require an agent token")
    message = request.app.state.messaging.reply(
        value.agent_id,
        data.request_id,
        data.result,
        kind=data.kind,
        requester_grant=getattr(request.state, "requester_grant", None),
    )
    return {"received": True, "duplicate": message["duplicate"], "message": message}
