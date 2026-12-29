"""Verify the gap between an SDK notification and the server's ASGI write."""

import asyncio
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("mcp")
from hivelane.adapters.mcp import stream_transport as transport


def exercise(scenario, *, fail_send=False):
    scope = {
        "type": "http",
        "method": "POST",
        "headers": [(b"mcp-method", b"events/stream"), (b"mcp-protocol-version", b"2026-07-28")],
    }
    packets = asyncio.Queue()

    async def receive():
        return {"type": "http.disconnect"}

    async def notify(notification, related_request_id):
        assert related_request_id == 0
        packets.put_nowait(notification.model_dump(mode="json", by_alias=True))

    async def app(scope, read, write):
        ctx = SimpleNamespace(
            request=SimpleNamespace(scope=scope),
            protocol_version="2026-07-28",
            method="events/stream",
            request_id=0,
            session=SimpleNamespace(send_notification=notify),
        )
        stream = transport.EventStream(ctx)
        task = asyncio.create_task(stream.event({"eventId": "evt_one"}))
        frame = await asyncio.wait_for(packets.get(), timeout=1)
        try:
            await scenario(task, frame, read, write)
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def send(message):
        if fail_send:
            raise OSError("socket closed")
        # Let the handler resume before the ASGI server accepts this chunk.
        await asyncio.sleep(0)

    asyncio.run(transport.ConfirmEventWrites(app)(scope, receive, send))


def packet(frame):
    return b"event: message\r\ndata: " + json.dumps(frame).encode() + b"\r\n\r\n"


def chunk(body):
    return {"type": "http.response.body", "body": body, "more_body": True}


def test_event_waits_for_matching_asgi_write():
    async def scenario(task, frame, read, write):
        assert not task.done()  # The SDK has returned, but no body has been written.
        data = packet(frame)
        await write(chunk(data[:-1]))
        await asyncio.sleep(0)
        assert not task.done()  # Partial frames cannot count as delivery.
        final = asyncio.create_task(write(chunk(data[-1:])))
        await asyncio.sleep(0)
        assert not final.done() and not task.done()
        await final
        await asyncio.wait_for(asyncio.shield(task), timeout=1)

    exercise(scenario)


@pytest.mark.parametrize("failure", ["drop", "event", "stream", "kind", "disconnect", "write"])
def test_unconfirmed_event_fails_closed(monkeypatch, failure):
    assert transport.WRITE_TIMEOUT <= 6
    monkeypatch.setattr(transport, "WRITE_TIMEOUT", 0.05)

    async def scenario(task, frame, read, write):
        if failure == "disconnect":
            await read()
            await write(chunk(packet(frame)))
        elif failure == "write":
            with pytest.raises(OSError):
                await write(chunk(packet(frame)))
        elif failure != "drop":
            if failure == "event":
                frame["params"]["eventId"] = "evt_other"
            elif failure == "stream":
                frame["params"]["_meta"][transport.SUBSCRIPTION] = "0"
            else:
                frame["method"] = "notifications/events/heartbeat"
            await write(chunk(packet(frame)))
        with pytest.raises(OSError):
            await task

    exercise(scenario, fail_send=failure == "write")
