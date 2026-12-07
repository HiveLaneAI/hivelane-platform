import test from "node:test";
import assert from "node:assert/strict";
import { readEvents } from "../../src/hivelane/web/live-updates.js";
function stream(parts) {
  return new ReadableStream({ start(controller) { for (const part of parts) controller.enqueue(new TextEncoder().encode(part)); controller.close(); } });
}
test("SSE handles chunk boundaries, CRLF, comments, retry and message IDs", async () => {
  const events = [];
  for await (const event of readEvents(stream([': heartbeat\r', '\nretry: 2000\r\nid: 7\r\nevent: rea', 'dy\r\ndata: {"cursor":7}\r', '\n\r\nid: 8\nevent: messages\ndata: {"conversation_ids":["one"]}\n\n']))) events.push(event);
  assert.deepEqual(events, [
    { type: "ready", id: "7", data: '{"cursor":7}' },
    { type: "messages", id: "8", data: '{"conversation_ids":["one"]}' },
  ]);
});
test("SSE ignores an unfinished event instead of acknowledging its cursor", async () => {
  const events = [];
  for await (const event of readEvents(stream(['id: 99\nevent: messages\ndata: {}']))) events.push(event);
  assert.deepEqual(events, []);
});
