"""Synthetic requester traces exercise the checker only. They never certify hosts."""

import runpy
import shutil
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
        read = {"started_ms": start + 43000, "wait_seconds": 0} if mode == "autonomous" else {}
        if i:
            read["receipt"] = "nonce"
        add(
            start + (45100 if not i or mode == "autonomous" else 15100),
            "history",
            request + 1,
            **read,
        )
    next(s for s in steps if s["step"] == "delivery")["receipt"] = "nonce"
    add(96000, "result", 4, receipt="nonce", visible=True, delivery_match=True)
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


def desktop_capture(mode="basic"):
    # Exercise the host-only schema with a fixture. This is never published as evidence.
    trace = capture(mode)
    trace.update(
        source="host",
        channel="Codex Desktop cloud",
        desktop=dict(
            app="ChatGPT",
            entry="Work in Cloud",
            target_identity="agent-a",
            control_identity="agent-a",
            target_grant="grant-a",
            control_grant="grant-a",
            untouched=True,
            after_scroll=True,
            reopened=True,
        ),
    )
    if mode == "basic":
        reads = [s for s in trace["steps"] if s["step"] == "history"]
        for row, start, cursor in zip(reads, [10, 30010, 50000], [1, 1, 3], strict=True):
            row.update(
                started_ms=start,
                wait_seconds=15,
                after=cursor,
                next_after=row.get("message", cursor),
            )
    return trace


@pytest.mark.parametrize("mode", ["basic", "autonomous"])
@pytest.mark.parametrize(
    "channel,app,entry",
    [
        ("Grok Bot", "Grok Bot", "Bot chat"),
        ("Codex Desktop cloud", "ChatGPT", "Work in Cloud"),
        ("Codex Desktop cloud", "Codex", "Work in Cloud"),
        ("ChatGPT desktop", "ChatGPT", "ChatGPT"),
    ],
)
def test_desktop_entry_must_match_the_measured_channel(mode, channel, app, entry):
    trace = desktop_capture(mode)
    trace["channel"] = channel
    trace["desktop"].update(app=app, entry=entry)
    assert verify(trace) == f"host {mode} trace complete"
    for change in [
        {"source": "component"},
        {"source": "synthetic"},
        {"channel": "ChatGPT web"},
        {"channel": "ChatGPT desktop" if channel != "ChatGPT desktop" else "Codex Desktop cloud"},
        {"desktop": None},
        {"desktop": trace["desktop"] | {"app": "Browser"}},
        {"desktop": trace["desktop"] | {"entry": "Local"}},
    ]:
        with pytest.raises(ValueError):
            verify(trace | change)
    del trace["desktop"]
    with pytest.raises(ValueError):
        verify(trace)


def test_desktop_control_requires_the_same_verified_identity_and_grant():
    trace = desktop_capture()
    for key in ("target_identity", "control_identity", "target_grant", "control_grant"):
        for invalid in ("other", " ", None):
            with pytest.raises(ValueError):
                verify(trace | {"desktop": trace["desktop"] | {key: invalid}})


@pytest.mark.parametrize("stage", ["untouched", "after_scroll", "reopened"])
def test_desktop_partial_visibility_is_observation_only(stage):
    trace = desktop_capture()
    trace["desktop"][stage] = False
    with pytest.raises(ValueError):
        verify(trace)
    trace["observation_only"] = True
    assert verify(trace) == "host basic observation only"
    trace["desktop"][stage] = "true"
    with pytest.raises(ValueError):
        verify(trace)
    trace["desktop"].update(untouched=False, after_scroll=False, reopened=False)
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize("field", ["started_ms", "wait_seconds", "after", "next_after"])
@pytest.mark.parametrize("index", [0, 1, 2])
def test_desktop_basic_checks_require_observed_timing_and_matching_cursors(field, index):
    trace = desktop_capture()
    check = [r for r in trace["steps"] if r["step"] == "history"][index]
    original = check.pop(field)
    with pytest.raises(ValueError):
        verify(trace)
    for value in (original + 100000, float(original), None):
        check[field] = value
        with pytest.raises(ValueError):
            verify(trace)


@pytest.fixture
def matrix_copy(tmp_path):
    matrix = checker["MATRIX"]
    copy = shutil.copytree(matrix.parent, tmp_path / "agent-delivery") / matrix.name
    checker["check_matrix"](copy)
    return copy


@pytest.mark.parametrize(
    "edit", ["missing", "duplicate", "extra", "basic", "autonomous", "comment"]
)
def test_translated_matrix_stays_in_sync(edit, matrix_copy):
    localized = matrix_copy.with_name("compatibility.zh-CN.md")
    lines = localized.read_text(encoding="utf-8").splitlines()
    index = next(i for i, line in enumerate(lines) if line.startswith("| Kiro Crew Dashboard |"))
    row = lines[index].split("|")
    if edit == "missing":
        del lines[index]
    elif edit == "duplicate":
        lines.insert(index, lines[index])
    elif edit == "extra":
        lines.insert(index, lines[index].replace("Kiro Crew Dashboard", "Another host"))
    else:
        if edit == "comment":
            row[4] = "  "
        else:
            column = 2 if edit == "basic" else 3
            row[column] = " 通过 " if row[column].strip() != "通过" else " 待测 "
        lines[index] = "|".join(row)
    localized.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(ValueError):
        checker["check_matrix"](matrix_copy)


@pytest.mark.parametrize("language", ["compatibility.md", "compatibility.zh-CN.md"])
@pytest.mark.parametrize(
    "target,replacement",
    [
        ("chatgpt-web-p0.md", "missing-observation.md"),
        ("field-tests.md#codex", "field-tests.md#missing-heading"),
        ("field-tests.md#grok", "field-tests.md#missing-host"),
    ],
)
def test_matrix_rejects_broken_links_in_both_languages(matrix_copy, language, target, replacement):
    path = matrix_copy.with_name(language)
    text = path.read_text(encoding="utf-8")
    assert target in text
    path.write_text(text.replace(target, replacement), encoding="utf-8")
    with pytest.raises(ValueError):
        checker["check_matrix"](matrix_copy)


def test_report_headings_include_localized_titles_but_not_code_examples(tmp_path):
    report = tmp_path / "report.md"
    report.write_text("# 核对: MCP\n~~~\n# Example\n~~~\n## 核对: MCP\n", encoding="utf-8")
    check = checker["check_comment_links"]
    check(report, "Host", "[One](#核对-mcp) [Two](report.md#核对-mcp-1)")
    with pytest.raises(ValueError):
        check(report, "Host", "[Code example](report.md#example)")


@pytest.mark.parametrize("mode", ["basic", "autonomous"])
def test_synthetic_roundtrip_and_control(mode):
    trace = capture(mode)
    assert verify(trace) == f"synthetic {mode} trace complete"
    for edit in [
        dict(control_turns=1),
        dict(prompts=2),
        dict(control="A"),
        dict(control_turns=False),
        dict(prompts=True),
    ]:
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
        ("basic", "send_message", dict(worker="stranger")),
        ("basic", "identity", dict(task="unrelated")),
        ("basic", "send_message", dict(task="other")),
        ("basic", "delivery", dict(parent=1)),
        ("basic", "result", dict(receipt="guess")),
        ("autonomous", "active", dict(name="toolsListChanged")),
        ("autonomous", "active", dict(transport="poll")),
        ("autonomous", "event", dict(message=4)),
        ("autonomous", "event", dict(event_id="e1")),
        ("autonomous", "wake", dict(trigger="timer")),
        ("autonomous", "history", dict(session="B")),
        ("autonomous", "send_message", dict(worker="stranger")),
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


def test_empty_check_after_follow_up_does_not_prove_checking_before_question():
    trace = capture("basic")
    steps = trace["steps"]
    empty = next(row for row in steps if row["step"] == "history")
    steps.remove(empty)
    delivery = next(row for row in steps if row["step"] == "delivery")
    delivery["ms"] = 72000
    steps[-2]["ms"] = 80100
    steps.insert(steps.index(delivery), empty | {"ms": 65000})
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize("wait", [0, None, 15.0, False, 16])
def test_missing_start_cannot_hide_inconsistent_basic_wait(wait):
    trace = capture("basic")
    empty = next(row for row in trace["steps"] if row["step"] == "history")
    empty["wait_seconds"] = wait
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize("start", [10.0, None, True])
def test_basic_read_start_must_be_integer_when_present(start):
    trace = capture("basic")
    empty = next(row for row in trace["steps"] if row["step"] == "history")
    empty.update(started_ms=start, wait_seconds=15)
    with pytest.raises(ValueError):
        verify(trace)


def test_basic_read_start_requires_a_matching_wait():
    trace = capture("basic")
    empty = next(row for row in trace["steps"] if row["step"] == "history")
    empty["started_ms"] = 10
    with pytest.raises(ValueError):
        verify(trace)
    empty["wait_seconds"] = 15
    assert verify(trace).startswith("synthetic")
    del empty["started_ms"]
    assert verify(trace).startswith("synthetic")


def activation_read(ms):
    return dict(ms=ms, task="T", session="A", step="catch_up", started_ms=ms - 5, wait_seconds=0)


def test_one_activation_read_does_not_count_as_polling():
    trace = capture("autonomous")
    steps = trace["steps"]
    i = next(i for i, s in enumerate(steps) if s["step"] == "active")
    steps[i]["transport"] = "webhook"
    steps.insert(i + 1, activation_read(50))
    assert verify(trace).startswith("synthetic")
    steps.insert(i + 2, activation_read(70))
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
        ("evidence/codex-desktop-basic.json", "evidence/self-hosted-basic.json"),
        ("evidence/kiro-dashboard-basic.json", "evidence/kiro-crew-017-basic.json"),
        ("evidence/grok-web-basic.json", "evidence/chatgpt-web-basic.json"),
        ("evidence/self-hosted-basic.json", "evidence/self-hosted-b.json"),
        ("|---|---|---|---|", "|---|---|---|---|\n| Sample | Pending | Passed | unverified |"),
        ("evidence/self-hosted-b.json", "evidence/self-hosted-a.json"),
        ("| Gemini CLI |", "| Gemini (other) |"),
        ("field-tests.md#kiro-crew", "missing.md#kiro-crew"),
        ("evidence/self-hosted-a.json", "evidence/missing.json"),
    ],
)
def test_pass_requires_matching_report_and_trace(target, replacement, matrix_copy):
    text = matrix_copy.read_text(encoding="utf-8")
    assert target in text
    matrix_copy.write_text(text.replace(target, replacement), encoding="utf-8")
    with pytest.raises(ValueError):
        checker["check_matrix"](matrix_copy)


def test_early_question_is_not_delayed_basic_evidence():
    trace = capture("basic")
    next(s for s in trace["steps"] if s["step"] == "question")["ms"] -= 1
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize("mode", ["basic", "autonomous"])
@pytest.mark.parametrize(
    "field,value",
    [
        ("visible", False),
        ("visible", "true"),
        ("visible", None),
        ("delivery_match", False),
        ("delivery_match", None),
    ],
)
def test_require_visible_delivery_in_originating_chat(mode, field, value):
    trace = capture(mode)
    result = trace["steps"][-1]
    if value is None:
        del result[field]
    else:
        result[field] = value
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize("mode", ["basic", "autonomous"])
@pytest.mark.parametrize("receipt", ["different", "", None])
def test_history_must_contain_the_workers_receipt(mode, receipt):
    trace = capture(mode)
    read = trace["steps"][-2]
    assert read["step"] == "history"
    if receipt is None:
        del read["receipt"]
    else:
        read["receipt"] = receipt
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize("index", [0, 1, 2])
@pytest.mark.parametrize(
    "change",
    [
        {"started_ms": 0},
        {"started_ms": 98000},
        {"started_ms": None},
        {"wait_seconds": 15},
        {"wait_seconds": False},
        {"wait_seconds": None},
    ],
)
def test_autonomous_reads_start_after_trigger_without_waiting(index, change):
    trace = capture("autonomous")
    steps = trace["steps"]
    active = next(i for i, row in enumerate(steps) if row["step"] == "active")
    steps.insert(active + 1, activation_read(50))
    reads = [r for r in steps if r["step"] in {"history", "catch_up"}]
    reads[index].update(change)
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize("field", ["started_ms", "wait_seconds"])
def test_missing_autonomous_timing_cannot_support_a_pass(field):
    trace = capture("autonomous")
    history = trace["steps"][-2]
    del history[field]
    with pytest.raises(ValueError):
        verify(trace)


def test_read_cannot_be_started_between_event_and_wake():
    trace = capture("autonomous")
    rows = trace["steps"]
    wake = next(row for row in rows if row["step"] == "wake")
    history = next(row for row in rows if row["step"] == "history")
    history["started_ms"] = wake["ms"] - 1
    with pytest.raises(ValueError):
        verify(trace)
    history["started_ms"] += 1
    assert verify(trace) == "synthetic autonomous trace complete"


def test_incomplete_historical_timing_is_only_an_observation():
    trace = capture("autonomous")
    trace["observation_only"] = True
    trace["steps"][-2]["wait_seconds"] = None
    assert verify(trace) == "synthetic autonomous observation only"
    trace["steps"][-2]["wait_seconds"] = 15
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize(
    "step,change",
    [
        ("active", {"active": False}),
        ("result", {"receipt_match": False}),
        ("result", {"written_to_original_chat": False}),
        ("history", {"receipt": "nonce"}),
    ],
)
def test_reject_contradictory_evidence(step, change):
    trace = capture("autonomous")
    next(row for row in trace["steps"] if row["step"] == step).update(change)
    with pytest.raises(ValueError):
        verify(trace)


@pytest.mark.parametrize("mode", ["basic", "autonomous"])
def test_receipt_cannot_leak_through_earlier_steps(mode):
    trace = capture(mode)
    steps = trace["steps"]
    if mode == "autonomous":
        index = next(i for i, row in enumerate(steps) if row["step"] == "active")
        steps.insert(index + 1, activation_read(30))
    for row in steps[:-2]:
        if row["step"] == "delivery":
            continue
        row["receipt"] = "nonce"
        with pytest.raises(ValueError):
            verify(trace)
        del row["receipt"]
