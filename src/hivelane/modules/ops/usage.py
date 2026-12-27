"""Read-only projections. Never open the gateway ledger from the web process."""

import json
import re
import sqlite3
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cached_tokens",
    "reasoning_tokens",
)
MAX_AGE = 3600


class Usage:
    def __init__(self):
        self.count = 0
        self.eligible = 0
        self.source = Counter()
        self.status = Counter()
        self.failure = Counter()
        self.cost = Counter()
        self.receipts = Counter()
        self.known = Counter()
        self.total = Counter()

    def add(self, r):
        self.count += 1
        self.source[r["usage_source"]] += 1
        self.status[r["status"]] += 1
        self.receipts[r["receipt_state"]] += 1
        if r["failure_code"]:
            self.failure[r["failure_code"]] += 1
        if r["usage_source"] == "duplicate":
            return
        self.eligible += 1
        for col in (*TOKEN_FIELDS, "estimated_nanos", "cost_nanos"):
            if r[col] is not None:
                self.known[col] += 1
                self.total[col] += r[col]
        if r["cost_nanos"] is not None:
            self.cost[r["currency"]] += r["cost_nanos"]

    def full(self, col):
        return self.total[col] if self.eligible and self.known[col] == self.eligible else None

    def stats(self):
        unit = next(iter(self.cost)) if len(self.cost) == 1 else None
        paid = self.full("cost_nanos") if unit else None
        return dict(
            calls=self.count,
            eligible_calls=self.eligible,
            outcomes=self.status,
            usage_sources=self.source,
            receipt_ids=self.receipts,
            failure_reasons=self.failure,
            estimated_cny_nanos=self.full("estimated_nanos"),
            priced_calls=self.known["estimated_nanos"],
            measured_calls=self.known["total_tokens"],
            known_tokens={k: self.total[k] for k in TOKEN_FIELDS if self.known[k]},
            settled_calls=self.known["cost_nanos"],
            outstanding_calls=self.eligible - self.known["cost_nanos"],
            settled_nanos_by_currency=self.cost,
            actual_cost_nanos=paid,
            currency=unit if paid is not None else None,
            **{k: self.full(k) for k in TOKEN_FIELDS},
        )


def _daily(db, start, end, captured):
    """Compare observed calls with closed days in this single-provider projection."""
    out = []
    stop = min(end, captured)
    first = datetime.fromtimestamp(start, ZONE).date().isoformat()
    last = datetime.fromtimestamp(stop, ZONE).date().isoformat()
    for b in db.execute(
        """SELECT day,model,input_tokens,output_tokens,cached_tokens,
                  amount_nanos,currency,checked_at
           FROM obs.bills WHERE day>=? AND day<? ORDER BY day,model""",
        (first, last),
    ):
        day = date.fromisoformat(b["day"])
        midnight = datetime.combine(day, datetime.min.time(), tzinfo=ZONE).timestamp()
        close = midnight + 86400
        if midnight < start or close > stop:
            continue
        # A match describes recorded observations. It cannot establish continuous capture.
        if (
            day.isoformat() != b["day"]
            or not close <= b["checked_at"] <= captured
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,191}", b["model"])
            or any(type(b[k]) is not int or b[k] < 0 for k in ("input_tokens", "output_tokens"))
            or (
                b["cached_tokens"] is not None
                and (
                    type(b["cached_tokens"]) is not int
                    or not 0 <= b["cached_tokens"] <= b["input_tokens"]
                )
            )
            or (b["currency"] is not None and not re.fullmatch("[A-Z]{3}", b["currency"]))
            or (
                b["amount_nanos"] is not None
                and (
                    type(b["amount_nanos"]) is not int or b["amount_nanos"] < 0 or not b["currency"]
                )
            )
        ):
            raise ValueError("Invalid daily statement")
        local = db.execute(
            """SELECT count(*) n, count(total_tokens) measured, sum(total_tokens) tokens,
            count(cost_nanos) settled, sum(cost_nanos) amount,
                 count(*) FILTER(WHERE currency=?) same_unit
            FROM obs.usage WHERE model=? AND started_at>=? AND started_at<?
                AND usage_source!='duplicate'""",
            (b["currency"], b["model"], midnight, close),
        ).fetchone()
        tokens = b["input_tokens"] + b["output_tokens"]
        token_delta = amount_delta = None
        if local["n"] and local["n"] == local["measured"]:
            token_delta = tokens - local["tokens"]
        if (
            b["amount_nanos"] is not None
            and local["n"]
            and local["same_unit"] == local["settled"] == local["n"]
        ):
            amount_delta = b["amount_nanos"] - local["amount"]
        out.append(
            dict(
                **dict(b),
                coverage="observed_only",
                billed_tokens=tokens,
                observed_tokens=local["tokens"],
                billed_minus_observed_tokens=token_delta,
                billed_minus_settled_nanos=amount_delta,
                tokens_match=token_delta == 0 if token_delta is not None else None,
                cost_match=amount_delta == 0 if amount_delta is not None else None,
            )
        )
    return out


_GROUP_KEYS = {
    "user": "h.buyer",
    "author": "h.seller",
    "agent": "h.worker_id",
    "skill": "h.service_id",
    "task": "h.id",
    "model": "m.model",
    "turn": "CASE WHEN h.id IS NOT NULL THEN t.id END",
    "segment": """CASE WHEN h.id IS NULL THEN 'unattributed'
            ELSE coalesce((SELECT segment FROM classification WHERE account_id=h.buyer
                              ORDER BY version DESC LIMIT 1),'pending') END""",
}


def _aggregate(c, *, start, end, now, group_by, limit, offset):
    version, at = c.execute("SELECT version,captured_at FROM obs.snapshot").fetchone()
    if version != 1 or not 0 < at <= now + 30:
        raise ValueError("Invalid snapshot")
    total = Usage()
    groups = {}
    unlinked = 0
    # Stream sorted group keys. Construct counters only for this page, while
    # calculating totals for the full window including unattributed dispatches.
    query = f"""SELECT {_GROUP_KEYS[group_by]} AS group_key,h.id AS task,
            m.status,m.usage_source,m.receipt_state,m.failure_code,m.input_tokens,m.output_tokens,
            m.total_tokens,m.cached_tokens,m.reasoning_tokens,m.estimated_nanos,m.cost_nanos,m.currency
        FROM obs.usage m
        LEFT JOIN credit_turns t ON t.id=m.turn_id AND t.channel='skill'
        LEFT JOIN hosted_tasks h ON t.reference=h.id AND t.buyer=h.buyer AND t.seller=h.seller
        WHERE m.started_at>=? AND m.started_at<? ORDER BY group_key"""
    previous = None
    count = 0
    for row in c.execute(query, (start, end)):
        total.add(row)
        unlinked += int(row["task"] is None)
        key = row["group_key"]
        if key is None:
            continue
        if key != previous:
            previous = key
            if offset <= count < offset + limit:
                groups[key] = Usage()
            count += 1
        if key in groups:
            groups[key].add(row)
    missing = c.execute(
        """SELECT count(*) FROM credit_turns t WHERE channel='skill'
        AND state='settled' AND created_at>=? AND created_at<?
        AND NOT EXISTS (SELECT 1 FROM obs.usage m WHERE m.turn_id=t.id)""",
        (start, min(at, end)),
    ).fetchone()[0]
    return dict(
        status="stale" if now - at >= MAX_AGE else "ok",
        captured_at=at,
        scope="all_accounts_including_unattributed",
        coverage="observed_only",
        total=total.stats(),
        unattributed_calls=unlinked,
        settled_turns_without_call=missing,
        group_by=group_by,
        groups=[dict(key=key, **items.stats()) for key, items in groups.items()],
        next_offset=offset + limit if count > offset + limit else None,
        supplier_days=_daily(c, start, end, at),
    )


def usage(c, root, **options):
    missing = {"status": "missing", "total": None}
    if root is None:
        return missing
    try:
        path = root / "usage.db"
        if not path.exists():
            return missing
        if path.is_symlink() or not path.is_file():
            raise ValueError("Invalid snapshot")
        c.execute("ATTACH DATABASE ? AS obs", (path.absolute().as_uri() + "?mode=ro&immutable=1",))
        return _aggregate(c, **options)
    except (OSError, ValueError, TypeError, OverflowError, sqlite3.Error, IndexError):
        return {"status": "unavailable", "total": None}


def _counts(values, keys):
    return {k: n for k, n in values.items() if k in keys and type(n) is int and n >= 0}


def projects(root, now):
    """The optional project rollup accepts bounded counts only, never raw PRs or board rows."""
    if root is None or not (root / "projects.json").exists():
        return {"status": "missing"}
    try:
        f = root / "projects.json"
        if f.is_symlink() or not f.is_file() or f.stat().st_size > 65536:
            raise ValueError
        doc = json.loads(f.read_bytes())
        if doc["version"] != 1 or not 0 < doc["as_of"] <= now + 30:
            raise ValueError
        pm, gh = doc["pm"], doc["github"]
        valid = {"ok", "partial", "invalid", "missing", "unavailable"}
        if pm["status"] not in valid or gh["status"] not in valid:
            raise ValueError
        captured = gh.get("captured_at")
        if captured is not None and not 0 < captured <= now + 30:
            raise ValueError
        ci = {"passed", "failed", "blocked", "none", "running", "unknown"}
        fields = {"open_prs", "draft_prs", "awaiting_first_review", "merged_prs_7d"}
        states = {
            "ready",
            "doing",
            "blocked",
            "review",
            "done",
            "pending",
            "paused",
            "failed",
            "stale_review",
            "unscheduled",
        }
        repos = {}
        for name, stats in gh.get("repositories", {}).items():
            if re.fullmatch(r"[a-z0-9-]{1,64}", name) and stats["default_branch_ci"] in ci:
                repos[name] = dict(
                    default_branch_ci=stats["default_branch_ci"], **_counts(stats, fields)
                )
        return dict(
            status="ok",
            as_of=doc["as_of"],
            pm=dict(
                status=pm["status"],
                stale=now - doc["as_of"] >= MAX_AGE,
                by_state=_counts(pm.get("by_state", {}), states),
                **_counts(
                    pm,
                    {
                        "proposals",
                        "linked_to_board",
                        "active",
                        "ready_unpaused",
                        "feedback_records",
                    },
                ),
            ),
            github=dict(
                status=gh["status"],
                captured_at=captured,
                stale=captured is None or now - captured >= MAX_AGE,
                repositories=repos,
                default_branch_ci=_counts(gh.get("default_branch_ci", {}), ci),
                observed_totals=_counts(gh.get("observed_totals") or {}, fields),
                **_counts(gh, {"expected_repositories", "observed_repositories"}),
            ),
        )
    except (
        KeyError,
        ValueError,
        TypeError,
        OSError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        return {"status": "unavailable"}
