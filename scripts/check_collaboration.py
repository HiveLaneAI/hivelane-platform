"""Validate the requester matrix or check a redacted, locally observed MCP timeline.

See docs/agent-delivery/requester-evidence.md for the capture format.
"""

import argparse
import json
import re
from collections import deque
from pathlib import Path
from urllib.parse import unquote, urlsplit

MATRIX = Path(__file__).resolve().parents[1] / "docs/agent-delivery/compatibility.md"
ZH_STATUSES = {
    "Pending": "待测",
    "Observed": "已观察",
    "Blocked": "受阻",
    "Failed": "未通过",
    "Passed": "通过",
}
DESKTOP_ENTRIES = {
    "Grok Bot": (("Grok Bot", "Bot chat"),),
    "Codex Desktop cloud": (("ChatGPT", "Work in Cloud"), ("Codex", "Work in Cloud")),
    "ChatGPT desktop": (("ChatGPT", "ChatGPT"),),
}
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
    "Kiro Crew Dashboard",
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


def heading_ids(path):
    """Collect GitHub-style fragments for the reports' Markdown headings."""
    anchors = set()
    fence = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if fence:
            if line.startswith(fence):
                fence = None
            continue
        if line.startswith(("```", "~~~")):
            fence = line[:3]
            continue
        if heading := re.match(r"^#{1,6}\s+(.+)", line):
            title = heading[1].strip().lower()
            slug = re.sub(r"[^\w -]", "", title).replace(" ", "-")
            anchor = slug
            index = 0
            while anchor in anchors:
                index += 1
                anchor = f"{slug}-{index}"
            anchors.add(anchor)
    return anchors


def check_comment_links(path, channel, note):
    for target in re.findall(r"\]\(([^)]*)\)", note):
        url = urlsplit(target)
        if url.scheme or url.netloc:
            continue
        report = path.parent / unquote(url.path) if url.path else path
        require(target and report.is_file(), f"Missing link for {channel}: {target}")
        if url.fragment:
            require(
                report.suffix == ".md" and unquote(url.fragment) in heading_ids(report),
                f"Missing heading for {channel}: {target}",
            )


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
        if not run.get("observation_only"):
            matched.add(run["mode"])
    require(modes <= matched, "Missing evidence for a passing mode")


def matrix_rows(path):
    _, separator, rows = path.read_text(encoding="utf-8").partition("|---|---|---|---|")
    require(separator, "Missing requester matrix")
    entries = {}
    for row in rows.strip().splitlines():
        if not row.startswith("|"):
            break
        channel, basic, autonomous, note = (cell.strip() for cell in row.strip("|").split("|"))
        require(channel and channel not in entries, "Missing or duplicate channel")
        require(note, f"Missing comment for {channel}")
        check_comment_links(path, channel, note)
        entries[channel] = basic, autonomous, note
    return entries


def check_matrix(path=MATRIX, translation=None):
    entries = matrix_rows(path)
    require(REQUIRED <= entries.keys(), "Missing a required client entry point")
    for channel, (basic, autonomous, note) in entries.items():
        require({basic, autonomous} <= ZH_STATUSES.keys(), "Record both modes")
        modes = {
            key
            for key, status in (("basic", basic), ("autonomous", autonomous))
            if status == "Passed"
        }
        if modes:
            verify_links(path.parent, channel, modes, note)
    localized = matrix_rows(translation or path.with_name("compatibility.zh-CN.md"))
    require(entries.keys() == localized.keys(), "The two matrices list different channels")
    for channel, (basic, autonomous, _) in entries.items():
        require(
            localized[channel][:2] == (ZH_STATUSES[basic], ZH_STATUSES[autonomous]),
            f"Status mismatch for {channel}",
        )


def verify_desktop(run, observation_only):
    # The same native app can offer both Codex and ChatGPT. Record the actual mode.
    evidence = run.get("desktop")
    require(run["source"] == "host" and isinstance(evidence, dict), "Need native chat evidence")
    require(
        (evidence.get("app"), evidence.get("entry")) in DESKTOP_ENTRIES[run["channel"]],
        "Wrong desktop entry point",
    )
    for field in ("identity", "grant"):
        target = evidence.get(f"target_{field}")
        control = evidence.get(f"control_{field}")
        require(
            isinstance(target, str) and target.strip() and target == control,
            f"Verify the same {field} in both chats",
        )
    views = [evidence.get(stage) for stage in ("untouched", "after_scroll", "reopened")]
    require(all(type(v) is bool for v in views) and any(views), "Record original-chat visibility")
    require(observation_only or all(views), "Partial desktop visibility is observation only")


def verify_desktop_cursor(check, sent):
    # This fixture has one linked reply per outgoing message and no pagination.
    after, next_after = check.get("after"), check.get("next_after")
    require("started_ms" in check, "Capture desktop read start time")
    require(type(after) is int and 0 < after == sent["message"], "Use the outgoing message cursor")
    require(
        type(next_after) is int
        and next_after >= after
        and next_after == check.get("message", after),
        "Advance only to the received message or retain the empty page cursor",
    )


def verify_event_read(read, trigger, observation_only):
    # A reply arriving before the read returns does not prove an event started it.
    start = read.get("started_ms")
    require(
        type(start) is int and trigger["ms"] <= start <= read["ms"],
        "Start the read after the subscription or wake",
    )
    wait = read.get("wait_seconds")
    if observation_only and "wait_seconds" in read and wait is None:
        return
    require(type(wait) is int and wait == 0, "Autonomous reads must be immediate")


def verify_result(delivery, history, result):
    require(delivery["message"] == result["message"], "Wrong final message")
    receipt = delivery["receipt"]
    require(
        isinstance(receipt, str)
        and receipt.strip()
        and receipt == history.get("receipt") == result["receipt"],
        "Match the receipt across Worker, history and final answer",
    )
    require(result.get("visible") is True, "Confirm a visible answer in the original chat")
    require(result.get("delivery_match") is True, "Check the delivered content")
    require(
        result.keys()
        <= {"step", "session", "task", "ms", "message", "receipt", "visible", "delivery_match"},
        "Use the documented result fields",
    )


def verify(run):
    """Check consistency only. Human review must establish the capture's provenance."""
    mode = run["mode"]
    source = run["source"]
    require(source in ("host", "component", "synthetic"), "Missing evidence source")
    require(run["channel"] and run["version"], "Record the client and version")
    require(mode in ("basic", "autonomous"), "Choose Basic or Autonomous")
    observation_only = run.get("observation_only", False)
    require(type(observation_only) is bool, "Invalid observation flag")
    desktop = run["channel"] in DESKTOP_ENTRIES
    if desktop:
        verify_desktop(run, observation_only)
    else:
        require("desktop" not in run, "Wrong channel for desktop evidence")
    for field, expected in (("prompts", 1), ("control_turns", 0)):
        require(type(run[field]) is int and run[field] == expected, "Check both transcripts")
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
        if step != "identity" or "task" in row:
            require(row["task"] == task, "Task changed")
        if "worker" in row or step in {"worker_read", "question", "delivery", "contact"}:
            require(row.get("worker") == worker, "Wrong Worker")
        if "receipt" in row and step not in {"delivery", "result"}:
            require(step == "history" and "message" in row, "Unexpected receipt outside delivery")
        # The Worker may read before or after the requester goes idle.
        (reads if step == "worker_read" else flow).append(row)

    def take(step):
        require(flow and flow[0]["step"] == step, f"Expected {step}")
        return flow.popleft()

    take("identity")
    autonomous = mode == "autonomous"
    seen, messages = set(), set()
    for send, reply in [("contact", "question"), ("send_message", "delivery")]:
        sent = take(send)
        if autonomous:
            if send == "contact":
                active = take("active")
                require(
                    active.keys() <= {"step", "session", "task", "ms", "name", "transport"},
                    "Use the documented active fields",
                )
                require(active["name"] == "message.created", "Missing business subscription")
                require(active["transport"] in ("push", "webhook"), "Need push or a host callback")
                if flow and flow[0]["step"] == "catch_up":
                    catch_up = take("catch_up")
                    verify_event_read(catch_up, active, observation_only)
                    require("message" not in catch_up, "Early reply in idle test")
            end = take("end_turn")
        else:
            checks = []
            while flow and flow[0]["step"] == "history":
                check = take("history")
                require("message" not in check, "History read before reply")
                checks.append(check)
            if send == "contact":
                require(checks, "Need an empty check before the first question")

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
        if autonomous:
            verify_event_read(history, wake, observation_only)
        else:
            previous = sent["ms"]
            for check in [*checks, history]:
                if desktop:
                    verify_desktop_cursor(check, sent)
                # Older captures may omit both fields. Reject contradictory timing
                # even when only the requested wait was recorded.
                if "started_ms" in check or "wait_seconds" in check:
                    wait = check.get("wait_seconds")
                    require(type(wait) is int and wait == 15, "Use bounded waits")
                if "started_ms" in check:
                    start = check["started_ms"]
                    require(
                        type(start) is int and previous <= start <= check["ms"], "Invalid start"
                    )
                    if "message" not in check or start < received["ms"]:
                        require(check["ms"] - start >= 15000, "Incomplete wait")
                else:
                    require(check["ms"] - previous >= 15000, "Checks too frequent")
                require(check["ms"] - sent["ms"] <= 600000, "Check beyond active window")
                previous = check["ms"]
        if reply == "delivery":
            verify_result(received, history, take("result"))
        else:
            require("receipt" not in history, "Unexpected receipt before delivery")

    require(not reads and not flow, "Unexpected extra activity")
    require(len(messages) == 4 and all(messages), "Reused or missing message id")
    verdict = "observation only" if observation_only else "trace complete"
    return f"{source} {mode} {verdict}"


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
