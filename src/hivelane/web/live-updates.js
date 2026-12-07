// Fetch-based SSE preserves the same-origin browser-session/CSRF boundary.
export async function* readEvents(body) {
  const reader = body.getReader(), decoder = new TextDecoder();
  let buffer = "", pendingCR = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      let text = decoder.decode(value, { stream: !done });
      if (pendingCR) {
        if (text.startsWith("\n")) text = text.slice(1);
        text = "\n" + text;
        pendingCR = false;
      }
      if (!done && text.endsWith("\r")) {
        pendingCR = true;
        text = text.slice(0, -1);
      }
      buffer += text.replace(/\r\n?/g, "\n");
      if (buffer.length > 262144) throw new Error("Event stream frame is too large");
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const event = { type: "message", data: [], id: null };
        for (const line of block.split("\n")) {
          if (line.startsWith(":")) continue;
          const colon = line.indexOf(":"), key = colon < 0 ? line : line.slice(0, colon);
          let value = colon < 0 ? "" : line.slice(colon + 1);
          if (value.startsWith(" ")) value = value.slice(1);
          if (key === "event") event.type = value;
          if (key === "data") event.data.push(value);
          if (key === "id" && !value.includes("\0")) event.id = value;
        }
        if (event.data.length) yield { ...event, data: event.data.join("\n") };
      }
      if (done) break;
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

export function startLiveUpdates({ onEvent, onStatus, onExpired }) {
  const controller = new AbortController();
  let cursor = null;
  const pause = (ms) => new Promise(resolve => {
    const finish = () => { clearTimeout(timer); controller.signal.removeEventListener("abort", finish); resolve(); };
    const timer = setTimeout(finish, ms);
    controller.signal.addEventListener("abort", finish, { once: true });
    if (controller.signal.aborted) finish();
  });
  (async () => {
    let failures = 0;
    while (!controller.signal.aborted) {
      onStatus(failures ? "Reconnecting…" : "Connecting…");
      try {
        const suffix = cursor === null ? "" : "?after=" + encodeURIComponent(cursor);
        const response = await fetch("/api/conversations/events" + suffix, {
          credentials: "same-origin",
          headers: { "X-Hivelane-Client": "browser", Accept: "text/event-stream" },
          signal: controller.signal,
        });
        if (response.status === 401 || response.status === 403) { onExpired(); return; }
        if (!response.ok || !response.headers.get("content-type")?.includes("text/event-stream")) throw new Error("Event stream unavailable");
        for await (const event of readEvents(response.body)) {
          if (controller.signal.aborted) return;
          if (event.type === "session-ended") { onExpired(); return; }
          await onEvent(event.type, JSON.parse(event.data));
          if (event.id !== null && /^\d+$/.test(event.id)) cursor = event.id;
          failures = 0;
          onStatus("Live updates");
        }
        throw new Error("Event stream disconnected");
      } catch (error) {
        if (controller.signal.aborted) return;
        failures += 1;
        onStatus(navigator.onLine ? "Reconnecting…" : "Offline · reconnecting…");
        await pause(Math.min(30000, 1000 * 2 ** Math.min(failures - 1, 5)) + Math.random() * 300);
      }
    }
  })();
  return () => controller.abort();
}
