from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from hivelane.modules.commerce.creem import MAX_BYTES as MAX_CREEM_BYTES
from hivelane.modules.hosted.package import MAX_BYTES as MAX_SKILL_BYTES
from hivelane.modules.messaging.attachments import MAX_FILE_BYTES


class RequestLimits:
    """Bound request memory, with a separate allowance for conversation file uploads."""

    def __init__(self, app, max_bytes=65536):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        chunks = []
        length = 0
        is_upload = (
            scope.get("method") == "POST"
            and scope["path"].startswith("/api/conversations/")
            and scope["path"].endswith("/attachments")
        )
        maximum = MAX_FILE_BYTES + 65536 if is_upload else self.max_bytes
        if scope["method"] == "POST" and scope["path"].rstrip("/") == "/api/v1/hosted/skills":
            maximum = MAX_SKILL_BYTES + 8192
        if scope["method"] == "POST" and scope["path"] == "/api/v1/credits/top-ups/webhook":
            maximum = MAX_CREEM_BYTES
        if is_upload:
            # Consume multipart data incrementally: Starlette spools file parts to disk.
            # Authentication and membership checks can reject a request before reading it.
            headers = dict(scope.get("headers", []))
            declared = headers.get(b"content-length")
            if declared and (
                len(declared) > 16 or not declared.isdigit() or int(declared) > maximum
            ):
                response = JSONResponse({"detail": "Upload body exceeds the file limit"}, 413)
                return await response(scope, receive, send)

            async def limited_receive():
                nonlocal length
                message = await receive()
                if message["type"] == "http.request":
                    length += len(message.get("body", b""))
                    if length > maximum:
                        raise HTTPException(413, "Upload body exceeds the file limit")
                return message

            return await self.app(scope, limited_receive, send)
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            length += len(chunk)
            if length > maximum:
                detail = (
                    "Upload body exceeds the file limit"
                    if is_upload or maximum != self.max_bytes
                    else "Request body exceeds 64 KiB"
                )
                response = JSONResponse({"detail": detail}, status_code=413)
                return await response(scope, receive, send)
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        consumed = False

        async def buffered_receive():
            nonlocal consumed
            if not consumed:
                consumed = True
                return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
            return await receive()

        return await self.app(scope, buffered_receive, send)
