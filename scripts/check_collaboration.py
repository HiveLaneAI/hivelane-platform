"""Validate the requester matrix or check a redacted, locally observed MCP timeline."""

import argparse
import json
import re
from collections import deque
from pathlib import Path

MATRIX = Path(__file__).resolve().parents[1] / "docs/agent-delivery/compatibility.md"
STATUSES = {"Pending", "Observed", "Blocked", "Failed", "Passed"}
REQUIRED = {
    "ChatGPT web",
    "ChatGPT desktop",
    "Codex Desktop local",
    "Codex Desktop cloud",
    "Codex app-server",
    "Codex CLI",
    "Claude web",
    "Claude desktop",
    "Claude Code terminal",
    "Claude Code cloud",
    "Kiro Crew",
    "Kiro Crew ACP / KAS",
    "Kiro IDE",
    "Kiro CLI",
    "Kiro web",
    "Kiro mobile",
    "Grok web",
    "Grok Bot",
    "Meta Muse",
    "OpenCode",
    "OpenClaw",
    "Hermes",
    "Cursor",
    "GitHub Copilot in VS Code",
    "Gemini CLI",
    "Self-hosted agent",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def verify_links(directory, channel, modes, note):
    reports = re.findall(r"\]\(([-a-z0-9]+\.md)(?:#[^)]*)?\)", note)
    require(reports and all((directory / f).is_file() for f in reports), "Missing host report")
    matched = set()
    for name in re.findall(r"\]\((evidence/[-a-z0-9]+\.json)\)", note):
        trace = directory / name
        require(trace.is_file(), "Missing host evidence")
        run = json.loads(trace.read_text(encoding="utf-8"))
        require(run["source"] == "host" and run["channel"] == channel, "Wrong host evidence")
        verify(run)
        matched.add(run["mode"])
    require(modes <= matched, "Missing evidence for a passing mode")


def check_matrix(path=MATRIX):
    channels = set()
    rows = path.read_text(encoding="utf-8").split("|---|---|---|---|", 1)[1].strip()
    for row in rows.splitlines():
        if not row.startswith("|"):
            break
        channel, basic, autonomous, note = (cell.strip() for cell in row.strip("|").split("|"))
        require(channel and channel not in channels, "Missing or duplicate channel")
        require({basic, autonomous} <= STATUSES and note, "Record both modes and evidence or gap")
        modes = {
            key
            for key, status in (("basic", basic), ("autonomous", autonomous))
            if status == "Passed"
        }
        if modes:
            verify_links(path.parent, channel, modes, note)
        channels.add(channel)
    require(REQUIRED <= channels, "Missing a required client entry point")


def verify(run):
    """Check consistency only. Human review must establish the capture's provenance."""
    mode = run["mode"]
    source = run["source"]
    require(source in ("host", "component", "synthetic"), "Missing evidence source")
    require(run["channel"] and run["version"], "Record the client and version")
    require(mode in ("basic", "autonomous"), "Choose Basic or Autonomous")
    require(run["prompts"] == 1 and run["control_turns"] == 0, "Check both transcripts")
    require(run["control"] and run["control"] != run["session"], "Use a separate control chat")

    steps = run["steps"]
    require(len(steps) > 1, "Missing contact")
    task, worker = steps[1].get("task"), steps[1].get("worker")
    require(task and worker and run["session"], "Missing task, Worker or chat")
    flow, reads = deque(), deque()
    last = 0
    for row in steps:
        at, step = row["ms"], row["step"]
        require(type(at) is int and at >= last, "Use monotonic elapsed milliseconds")
        last = at
        require(row["session"] == run["session"], "Session changed")
        if step != "identity":
            require(row["task"] == task, "Task changed")
        if step in {"worker_read", "question", "delivery", "contact"}:
            require(row["worker"] == worker, "Wrong Worker")
        # The Worker may read before or after the requester goes idle.
        (reads if step == "worker_read" else flow).append(row)

    def take(step):
        require(flow and flow[0]["step"] == step, f"Expected {step}")
        return flow.popleft()

    take("identity")
    autonomous = mode == "autonomous"
    seen, messages = set(), set()
    empty_checks = 0
    for send, reply in [("contact", "question"), ("send_message", "delivery")]:
        sent = take(send)
        if autonomous:
            if send == "contact":
                active = take("active")
                require(active["name"] == "message.created", "Missing business subscription")
                require(active["transport"] in ("push", "webhook"), "Need push or a host callback")
                if flow and flow[0]["step"] == "catch_up":
                    require("message" not in take("catch_up"), "Early reply in idle test")
            end = take("end_turn")
        else:
            checks = []
            while flow and flow[0]["step"] == "history":
                check = take("history")
                require("message" not in check, "History read before reply")
                checks.append(check)
                empty_checks += 1

        received = take(reply)
        if not autonomous and reply == "question":
            require(received["ms"] - sent["ms"] >= 40000, "Delay the first question")
        require(reads, "Missing Worker read")
        read = reads.popleft()
        require(sent["ms"] <= read["ms"] <= received["ms"], "Worker read outside request")
        require(sent["message"] == read["message"] == received["parent"], "Wrong reply link")
        messages.update([sent["message"], received["message"]])
        if autonomous:
            require(end["ms"] < received["ms"], "No idle interval")
            event, wake = take("event"), take("wake")
            require(event["message"] == received["message"], "Wrong event")
            trigger = event["event_id"]
            require(trigger and trigger == wake["trigger"] and trigger not in seen, "Wake mismatch")
            seen.add(trigger)
        history = take("history")
        require(received["message"] == history["message"], "Wrong history result")
        if not autonomous:
            previous = sent["ms"]
            for check in [*checks, history]:
                if "started_ms" in check:
                    start = check["started_ms"]
                    require(previous <= start <= check["ms"], "Overlapping checks")
                    require(check["wait_seconds"] == 15, "Use bounded waits")
                    if "message" not in check or start < received["ms"]:
                        require(check["ms"] - start >= 15000, "Incomplete wait")
                else:
                    require(check["ms"] - previous >= 15000, "Checks too frequent")
                require(check["ms"] - sent["ms"] <= 600000, "Check beyond active window")
                previous = check["ms"]
        if reply == "delivery":
            result = take("result")
            require(received["message"] == result["message"], "Wrong final message")
            receipt = received["receipt"]
            require(receipt and receipt == result["receipt"], "Missing receipt")

    require(autonomous or empty_checks, "Need a delayed reply and more than one check")
    require(not reads and not flow, "Unexpected extra activity")
    require(len(messages) == 4 and all(messages), "Reused or missing message id")
    return f"{source} {mode} trace complete"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, nargs="?")
    args = parser.parse_args()
    try:
        if args.trace:
            print(verify(json.loads(args.trace.read_text(encoding="utf-8"))))
        else:
            check_matrix()
            print("Matrix complete. No host tests run.")
    except (OSError, KeyError, IndexError, TypeError, ValueError):
        parser.error("Invalid or incomplete evidence. Check docs/agent-delivery/compatibility.md.")


if __name__ == "__main__":
    main()
