"""Synthetic requester traces exercise the checker only. They never certify hosts."""

import runpy
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts/check_collaboration.py"
checker = runpy.run_path(str(SCRIPT))
verify = checker["verify"]


def capture(mode):
    steps = []

    def add(ms, step, message=None, **values):
        item = dict(ms=ms, step=step, task="T", session="A", **values)
        if message is not None:
            item["message"] = message
        steps.append(item)

    add(0, "identity")
    add(10, "contact", 1, worker="W")
    for i, start in enumerate([10, 50000]):
        request = 2 * i + 1
        if i:
            add(start, "send_message", request)
        add(start + 5, "worker_read", request, worker="W")
        if mode == "autonomous":
            if not i:
                add(20, "active", transport="push", name="message.created")
            add(start + 900, "end_turn")
        elif not i:
            add(start + 15000, "history")
        add(
            start + (40000 if not i else 11000),
            "delivery" if i else "question",
            request + 1,
            worker="W",
            parent=request,
        )
        if mode == "autonomous":
            add(start + 42000, "event", request + 1, event_id=f"e{i}")
            add(start + 42500, "wake", trigger=f"e{i}")
        add(start + (45100 if not i or mode == "autonomous" else 15100), "history", request + 1)
    next(s for s in steps if s["step"] == "delivery")["receipt"] = "nonce"
    add(96000, "result", 4, receipt="nonce")
    return dict(
        channel="Reference",
        source="synthetic",
        version="1",
        mode=mode,
        session="A",
        control="B",
        control_turns=0,
        prompts=1,
        steps=steps,
    )


def test_compatibility_matrix():
    checker["check_matrix"]()


@pytest.mark.parametrize("mode", ["basic", "autonomous"])
def test_synthetic_roundtrip_and_control(mode):
    trace = capture(mode)
    assert verify(trace) == f"synthetic {mode} trace complete"
    for edit in [dict(control_turns=1), dict(prompts=2), dict(control="A")]:
        with pytest.raises(ValueError):
            verify(trace | edit)
    for index in range(len(trace["steps"])):
        steps = trace["steps"][:]
        del steps[index]
        with pytest.raises(ValueError):
            verify(trace | dict(steps=steps))


@pytest.mark.parametrize(
    "mode,step,change",
    [
        ("basic", "history", dict(ms=20)),
        ("basic", "history", dict(ms=35000)),
        ("basic", "worker_read", dict(worker="stranger")),
        ("basic", "send_message", dict(task="other")),
        ("basic", "delivery", dict(parent=1)),
        ("basic", "result", dict(receipt="guess")),
        ("autonomous", "active", dict(name="toolsListChanged")),
        ("autonomous", "active", dict(transport="poll")),
        ("autonomous", "event", dict(message=4)),
        ("autonomous", "event", dict(event_id="e1")),
        ("autonomous", "wake", dict(trigger="timer")),
        ("autonomous", "history", dict(session="B")),
    ],
)
def test_reject_incomplete_evidence(mode, step, change):
    trace = capture(mode)
    next(s for s in trace["steps"] if s["step"] == step).update(change)
    with pytest.raises(ValueError):
        verify(trace)


def test_autonomous_cannot_use_polling_or_busy_delivery():
    trace = capture("autonomous")
    steps = trace["steps"]
    i = next(i for i, s in enumerate(steps) if s["step"] == "question")
    steps.insert(i, dict(step="history", task="T", session="A", ms=31000))
    with pytest.raises(ValueError):
        verify(trace)
    steps.pop(i)
    steps[i - 1]["ms"] = steps[i]["ms"] + 50
    steps[i - 1], steps[i] = steps[i], steps[i - 1]
    with pytest.raises(ValueError):
        verify(trace)


def test_bound_and_stop_basic_checks():
    trace = capture("basic")
    steps = trace["steps"]
    empty = next(s for s in steps if s["step"] == "history")
    index = steps.index(empty)
    for row in steps[index + 1 :]:
        row["ms"] += 60000
    steps.insert(index + 1, empty | {"ms": 45010})
    assert verify(trace).startswith("synthetic")
    steps.append(empty | {"ms": 160000})
    with pytest.raises(ValueError):
        verify(trace)
    steps.pop()
    for row in steps[index + 2 :]:
        row["ms"] += 600000
    with pytest.raises(ValueError):
        verify(trace)


def test_one_activation_read_does_not_count_as_polling():
    trace = capture("autonomous")
    steps = trace["steps"]
    i = next(i for i, s in enumerate(steps) if s["step"] == "active")
    steps[i]["transport"] = "webhook"
    steps.insert(i + 1, dict(ms=50, task="T", session="A", step="catch_up"))
    assert verify(trace).startswith("synthetic")
    steps.insert(i + 2, dict(ms=70, task="T", session="A", step="catch_up"))
    with pytest.raises(ValueError):
        verify(trace)


def test_bounded_reads_can_return_immediately_for_ready_messages_only():
    trace = capture("basic")
    checks = [row for row in trace["steps"] if row["step"] == "history"]
    checks[0].update(started_ms=10, wait_seconds=15)
    checks[1].update(started_ms=40100, ms=40101, wait_seconds=15)
    assert verify(trace).startswith("synthetic")
    for edit in [dict(started_ms=10), dict(wait_seconds=0), dict(started_ms=39000)]:
        checks[1].update(started_ms=40100, wait_seconds=15)
        checks[1].update(edit)
        with pytest.raises(ValueError):
            verify(trace)


@pytest.mark.parametrize(
    "target,replacement",
    [
        ("evidence/self-hosted-basic.json", "evidence/self-hosted-b.json"),
        ("Kiro Crew | Pending | Pending", "Kiro Crew | Pending | Passed"),
        ("| Gemini CLI |", "| Gemini (other) |"),
        ("field-tests.md#kiro-crew", "missing.md#kiro-crew"),
        ("evidence/self-hosted-a.json", "evidence/missing.json"),
    ],
)
def test_pass_requires_matching_report_and_trace(target, replacement, tmp_path):
    import shutil

    matrix = checker["MATRIX"]
    shutil.copytree(matrix.parent / "evidence", tmp_path / "evidence")
    shutil.copy(matrix.parent / "field-tests.md", tmp_path)
    text = matrix.read_text()
    assert target in text
    sample = tmp_path / "compatibility.md"
    sample.write_text(text.replace(target, replacement))
    with pytest.raises(ValueError):
        checker["check_matrix"](sample)


def test_early_question_is_not_delayed_basic_evidence():
    trace = capture("basic")
    next(s for s in trace["steps"] if s["step"] == "question")["ms"] -= 1
    with pytest.raises(ValueError):
        verify(trace)
