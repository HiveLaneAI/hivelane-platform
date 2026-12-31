"""Offline, synthetic single-tool cohorts. No host is certified by these fixtures."""

import json
import runpy
from copy import deepcopy
from pathlib import Path

import pytest

checker = runpy.run_path(str(Path(__file__).parents[1] / "scripts/check_collaboration.py"))
verify = checker["verify"]


def cohort(mode="autonomous", reward=90):
    events = mode == "autonomous"
    orders, turns = [], []
    auth = dict(identity="requester", grant="connection")
    for n in range(3 if events else 1):
        task, session, receipt = f"task-{n}", f"session-{n}", f"receipt-{n}"
        steps = []

        def add(ms, step, **fields):
            steps.append(dict(step=step, ms=ms + n * 100, task=task, session=session, **fields))

        turn = f"start-{n}"
        for i in range(3):
            start = i * 50000
            msg = i * 6 + n + 1
            reply = msg + 3
            when = 41000 if not i else 11000
            final = i == 2
            proof = dict(receipt=receipt) if final else {}
            if not i:
                add(start, "handoff", message=msg, worker="W", offer=f"offer-{n}", turn=turn)
                if events:
                    subscription = f"route-{n}"
                    add(
                        80,
                        "active",
                        subscription=subscription,
                        name="message.created",
                        transport="push",
                    )
                    add(90, "catch_up", started_ms=85 + n * 100, wait_seconds=0, turn=turn)
            else:
                add(start, "answer", message=msg, parent=msg - 3, turn=turn)
            if events:
                add(start + 100, "end_turn", turn=turn)
            add(start + 6000, "worker_read", worker="W", message=msg)
            if not events and not i:
                add(
                    15000,
                    "read",
                    started_ms=0,
                    wait_seconds=15,
                    after=msg,
                    next_after=msg,
                    turn=turn,
                )
            add(
                start + when,
                "delivery" if final else "question",
                parent=msg,
                message=reply,
                worker="W",
                **proof,
            )
            if events:
                trigger = f"event-{msg}"
                turn = f"turn-{msg}"
                add(
                    start + when + 100,
                    "event",
                    message=reply,
                    event_id=trigger,
                    subscription=subscription,
                )
                add(start + when + 200, "wake", trigger=trigger, turn=turn)
                add(
                    start + when + 300,
                    "read",
                    started_ms=start + when + 250 + n * 100,
                    wait_seconds=0,
                    turn=turn,
                    message=reply,
                    **proof,
                )
            else:
                begin = 30000 if not i else start
                add(
                    begin + 15000,
                    "read",
                    started_ms=begin,
                    wait_seconds=15,
                    after=msg,
                    next_after=reply,
                    message=reply,
                    turn=turn,
                    **proof,
                )
            turns.append(
                dict(
                    task=task,
                    message=msg,
                    id=f"tx-{msg}",
                    state="settled" if final else "released",
                    reward=reward,
                )
            )
        add(
            120000,
            "result",
            turn=turn,
            message=reply,
            receipt=receipt,
            visible=True,
            delivery_match=True,
        )
        orders.append(
            dict(
                **auth,
                session=session,
                task=task,
                steps=steps,
                prompts=1,
                event_approvals=int(events),
                tool_approvals=0,
                post_handoff_matches=0,
                view=dict(terminal=receipt, transcript=receipt),
            )
        )

    return dict(
        schema=2,
        source="synthetic",
        channel="Claude Code terminal",
        version="1",
        platform="build",
        mode=mode,
        tools=["ask_for_help"],
        worker=dict(id="W", kind="Kiro", version="test", model="test"),
        control=dict(
            **auth,
            session="silent",
            turns=0,
            orders=0,
            subscriptions=0,
            started_ms=0,
            ended_ms=900000,
        ),
        orders=orders,
        ledger=dict(
            price=100,
            reward=reward,
            turns=turns,
            before=dict(buyer=10000, seller=10000, held=0, pending=0),
            after=dict(
                buyer=10000 - len(orders) * 100,
                seller=10000 + reward * len(orders),
                held=0,
                pending=0,
            ),
        ),
    )


def step(run, name, index=0, chat=0):
    return [s for s in run["orders"][chat]["steps"] if s["step"] == name][index]


@pytest.mark.parametrize("mode", ["basic", "autonomous"])
def test_full_cohort_and_each_required_step(mode):
    trial = cohort(mode, reward=73)
    assert verify(trial) == f"synthetic {mode} single-tool cohort complete"
    for index, row in enumerate(trial["orders"][0]["steps"]):
        edited = deepcopy(trial)
        del edited["orders"][0]["steps"][index]
        if row["step"] == "catch_up":
            assert verify(edited).startswith("synthetic")
        else:
            with pytest.raises(ValueError):
                verify(edited)


def test_synthetic_trace_cannot_confer_a_host_pass(tmp_path):
    run = cohort()
    (tmp_path / "evidence").mkdir()
    (tmp_path / "evidence/run.json").write_text(json.dumps(run))
    (tmp_path / "report.md").write_text("test")
    with pytest.raises(ValueError, match="Wrong host"):
        checker["verify_links"](
            tmp_path,
            run["channel"],
            {"autonomous"},
            "[report](report.md) [trial](evidence/run.json)",
        )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("schema", 3),
        ("channel", "Unrecognized client"),
        ("tools", ["ask_for_help", "identity"]),
        ("worker.kind", "script"),
        ("worker.id", "requester"),
        ("control.turns", 1),
        ("control.turns", False),
        ("control.orders", 1),
        ("control.subscriptions", 1),
        ("control.grant", "different"),
        ("control.started_ms", 1),
        ("control.ended_ms", 120000),
        ("orders.1.session", "silent"),
        ("orders.1.session", "session-0"),
        ("orders.1.prompts", 2),
        ("orders.1.event_approvals", 2),
        ("orders.1.tool_approvals", 1),
        ("orders.1.identity", "other"),
        ("orders.1.post_handoff_matches", 1),
        ("orders.1.view.terminal", "receipt-0"),
        ("ledger.after.buyer", 9600),
        ("ledger.after.seller", 10300),
        ("ledger.after.held", 1),
        ("ledger.after.pending", 5),
        ("ledger.reward", 100),
        ("ledger.turns.0.state", "settled"),
        ("ledger.turns.2.state", "released"),
        ("ledger.turns.0.id", "tx-2"),
        ("ledger.turns.0.task", "task-1"),
        ("ledger.turns.0.message", True),
    ],
)
def test_group_contradictions(path, value):
    run = cohort()
    field = run
    *prefix, key = path.split(".")
    for name in prefix:
        field = field[int(name)] if isinstance(field, list) else field[name]
    field[key] = value
    with pytest.raises(ValueError):
        verify(run)


@pytest.mark.parametrize(
    ("name", "index", "change"),
    [
        ("handoff", 0, dict(offer="offer-1")),
        ("active", 0, dict(transport="poll")),
        ("active", 0, dict(subscription="route-1")),
        ("worker_read", 1, dict(message=8)),
        ("worker_read", 0, dict(ms=5100)),
        ("worker_read", 1, dict(worker="stranger")),
        ("question", 1, dict(parent=8)),
        ("answer", 1, dict(parent=11)),
        ("event", 1, dict(subscription="route-1")),
        ("event", 2, dict(message=5)),
        ("wake", 1, dict(trigger="event-8")),
        ("wake", 2, dict(turn="turn-7")),
        ("read", 0, dict(started_ms=41100)),
        ("read", 1, dict(wait_seconds=15)),
        ("read", 2, dict(task="task-2")),
        ("result", 0, dict(delivery_match=False)),
        ("result", 0, dict(visible=False)),
        ("result", 0, dict(session="session-1")),
        ("delivery", 0, dict(receipt="receipt-1")),
        ("question", 0, dict(receipt="receipt-0")),
    ],
)
def test_event_flow_contradictions(name, index, change):
    run = cohort()
    step(run, name, index).update(change)
    with pytest.raises(ValueError):
        verify(run)


def test_cross_chat_replay_and_individually_valid_but_serial_orders():
    run = cohort()
    step(run, "event", chat=1)["event_id"] = step(run, "wake", chat=1)["trigger"] = "event-1"
    with pytest.raises(ValueError, match="Reused event"):
        verify(run)
    run = cohort()
    for row in run["orders"][2]["steps"]:
        row["ms"] += 130000
        if "started_ms" in row:
            row["started_ms"] += 130000
    with pytest.raises(ValueError, match="all three chats"):
        verify(run)


def test_message_ids_preserve_the_worker_gate_across_all_three_chats():
    run = cohort()
    # Keep every parent, receipt and ledger row consistent within its own chat.
    # A response cannot have been stored before the last handoff in this batch.
    for name in ("question", "event", "read"):
        step(run, name, chat=0)["message"] = 2
    step(run, "answer", chat=0)["parent"] = 2
    for name in ("handoff", "worker_read"):
        step(run, name, chat=1)["message"] = 4
    step(run, "question", chat=1)["parent"] = 4
    run["ledger"]["turns"][3]["message"] = 4
    with pytest.raises(ValueError, match="Worker gate"):
        verify(run)


def test_concurrent_response_ids_need_not_follow_session_or_completion_order():
    run = cohort()
    # Two responses can commit in one order but finish at the host in another.
    for chat, message in ((0, 6), (2, 4)):
        for name in ("question", "event", "read"):
            step(run, name, chat=chat)["message"] = message
        step(run, "answer", chat=chat)["parent"] = message
    assert verify(run).startswith("synthetic autonomous")


def test_wrong_group_size_duplicate_entries_and_extra_reads():
    for collection in ["orders", "ledger", "steps"]:
        run = cohort()
        rows = {
            "orders": run["orders"],
            "ledger": run["ledger"]["turns"],
            "steps": run["orders"][0]["steps"],
        }[collection]
        index = rows.index(step(run, "read")) if collection == "steps" else 0
        rows.insert(index, rows[index])
        with pytest.raises(ValueError):
            verify(run)


@pytest.mark.parametrize(
    ("index", "change"),
    [
        (0, dict(next_after=2)),
        (0, dict(ms=14999)),
        (0, dict(started_ms=True)),
        (1, dict(after=3)),
        (2, dict(wait_seconds=16)),
        (2, dict(started_ms=64999)),
        (2, dict(wait_seconds=0)),
        (3, dict(next_after=1)),
    ],
)
def test_basic_empty_and_linked_checks(index, change):
    run = cohort("basic")
    step(run, "read", index).update(change)
    with pytest.raises(ValueError):
        verify(run)


def test_basic_ready_reads_and_expiry():
    run = cohort("basic")
    read = step(run, "read", -1)
    read.update(started_ms=read["ms"] - 1, wait_seconds=0)
    assert verify(run).startswith("synthetic basic")
    read["ms"] = 700001
    step(run, "result")["ms"] = 700002
    with pytest.raises(ValueError, match="Basic timing"):
        verify(run)


def test_basic_wait_can_start_in_same_millisecond_as_reply_but_not_later():
    run = cohort("basic")
    reply_ms = step(run, "question", 1)["ms"]
    read = step(run, "read", 2)
    read.update(started_ms=reply_ms, ms=reply_ms + 15000)
    assert verify(run).startswith("synthetic basic")
    read.update(started_ms=reply_ms + 1, ms=reply_ms + 15001)
    with pytest.raises(ValueError, match="available reply"):
        verify(run)


def test_automatic_webhook_and_native_receipt_views():
    run = cohort()
    run["channel"] = "Codex Desktop local"
    for order in run["orders"]:
        order["event_approvals"] = 0
        receipt = order["view"]["terminal"]
        order["view"] = dict(
            app="Codex", entry="Local", untouched=receipt, after_scroll=receipt, reopened=receipt
        )
        order["steps"][1]["transport"] = "webhook"
    assert verify(run).startswith("synthetic autonomous")
    for change in [
        {"untouched": False},
        {"after_scroll": "receipt-0"},
        {"reopened": "other"},
        {"entry": "Work in Cloud"},
    ]:
        invalid = deepcopy(run)
        invalid["orders"][1]["view"].update(change)
        with pytest.raises(ValueError):
            verify(invalid)


@pytest.mark.parametrize("untouched", [None, False, "", "different-receipt"])
def test_webhook_read_and_reopened_receipt_do_not_prove_untouched_display(untouched):
    """A saved Web answer may only become visible after scrolling."""
    run = cohort()
    run["channel"] = "ChatGPT web"
    for order in run["orders"]:
        order["event_approvals"] = 0
        receipt = order["view"]["terminal"]
        order["view"] = dict(untouched=receipt, after_scroll=receipt, reopened=receipt)
        order["steps"][1]["transport"] = "webhook"
    assert verify(run).startswith("synthetic autonomous")
    run["orders"][2]["view"]["untouched"] = untouched
    with pytest.raises(ValueError, match="Unexpected untouched"):
        verify(run)
