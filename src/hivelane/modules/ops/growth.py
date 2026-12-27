"""Read-only growth metrics on an administrator's Platform snapshot.

Business events, logins, deliveries and purchases are independent facts. Reduce
them to one record per selected owner before computing any user-based ratio.
"""

import math

# Shanghai has used UTC+8 throughout Platform history. The reported Unix times
# are nonnegative. Integer seconds avoid rounding a late event into tomorrow.
_DAY = 86_400
_OFFSET = 8 * 3600
_RETENTION = (1, 7, 30)
_STAGES = ("matched", "active", "ordered", "delivered", "completed", "paid", "net_paid")

# Only service jobs can turn a message into business activity. Do not count
# worker notifications, system events, plain conversations or delivery retries.
_FACTS = """
WITH members AS (
    SELECT a.id, a.created_at, a.created_at >= :start AS joined,
        (CAST(a.created_at AS INTEGER) + :offset) / :day AS signup_day
    FROM accounts a
    WHERE a.id <> 'hivelane-connection-check' AND a.username NOT GLOB '!*'
      AND a.created_at < :end
      AND (:segment='all' OR coalesce((
          SELECT segment FROM classification c WHERE c.account_id=a.id
          ORDER BY version DESC LIMIT 1
      ),'pending')=:segment)
),
jobs(channel, reference, buyer, seller, created_at, completed) AS (
    SELECT 'skill', id, buyer, seller, created_at, status='completed' AND updated_at<:as_of
    FROM hosted_tasks WHERE created_at>=:start AND created_at<:as_of
    UNION ALL
    SELECT 'agent', j.conversation_id, b.account_id, s.account_id, j.created_at,
           j.state='completed'
    FROM service_jobs j JOIN conversations c ON c.id=j.conversation_id
    JOIN agents b ON b.id=c.initiator_id JOIN agents s ON s.id=c.recipient_id
    WHERE c.initiator_id <> 'hivelane-connection-check'
      AND j.created_at>=:start AND j.created_at<:as_of
),
events(actor, at, kind) AS (
    SELECT account_id, created_at, 'match' FROM matching_sessions
    WHERE created_at>=:start AND created_at<:as_of
    UNION ALL
    SELECT a.account_id, r.created_at, 'post'
    FROM requests r JOIN agents a ON a.id=r.author_id
    WHERE r.created_at>=:start AND r.created_at<:as_of
    UNION ALL
    SELECT t.buyer, m.created_at, 'input'
    FROM hosted_messages m JOIN hosted_tasks t ON t.id=m.task_id
    WHERE m.role='buyer' AND m.created_at>=:start AND m.created_at<:as_of
    UNION ALL
    SELECT a.account_id, m.created_at, 'input'
    FROM messages m JOIN conversations c ON c.id=m.conversation_id
    JOIN agents a ON a.id=m.sender_id JOIN service_jobs j ON j.conversation_id=c.id
    WHERE m.sender_id=c.initiator_id AND m.requires_response=1
      AND c.initiator_id <> 'hivelane-connection-check'
      AND m.created_at>=:start AND m.created_at<:as_of
    UNION ALL
    SELECT buyer, created_at, CASE WHEN completed THEN 'completed' ELSE 'order' END FROM jobs
    UNION ALL
    SELECT t.buyer, t.updated_at, 'delivery'
    FROM credit_turns t JOIN jobs j ON j.channel=t.channel AND j.reference=t.reference
      AND j.buyer=t.buyer AND j.seller=t.seller
    WHERE t.state='settled' AND t.updated_at>=:start AND t.updated_at<:as_of
    UNION ALL
    SELECT p.account_id, p.paid_at, CASE WHEN coalesce((
        SELECT sum(r.hundredths) FROM creem_reversals r
        WHERE r.checkout_ref=p.id AND r.posted_at<:as_of
    ),0) < p.credits*100 THEN 'net_paid' ELSE 'refunded' END
    FROM creem_checkouts p
    WHERE p.mode='live' AND p.paid_total>0 AND p.paid_at>=:start AND p.paid_at<:as_of
    UNION ALL
    SELECT account_id, at, kind FROM login_event WHERE at>=:login_start AND at<:end
),
facts AS (
    SELECT m.id, m.joined, m.signup_day, e.kind, e.at<:end AS in_window,
        e.kind IN ('match','post','input') AS active,
        (CAST(e.at AS INTEGER)+:offset) / :day - m.signup_day AS age
    FROM members m LEFT JOIN events e ON e.actor=m.id AND e.at>=m.created_at
),
owners AS (
    SELECT id, joined, signup_day,
           count(*) FILTER (WHERE kind='login') AS logins,
           count(*) FILTER (WHERE kind='registration_session') AS registration_sessions,
           count(*) FILTER (WHERE in_window AND kind IN ('order','completed')) AS orders,
           max(in_window AND active) AS active_in_window,
           max(kind='match') AS matched, max(active) AS active,
           max(kind IN ('order','completed')) AS ordered,
           max(kind='delivery') AS delivered, max(kind='completed') AS completed,
           max(kind IN ('net_paid','refunded')) AS paid, max(kind='net_paid') AS net_paid,
           max(active AND age=1) AS d1,
           max(active AND age=7) AS d7,
           max(active AND age=30) AS d30
    FROM facts GROUP BY id
)
SELECT count(*) FILTER (WHERE joined) AS registrations,
       count(*) FILTER (WHERE active_in_window) AS active_users,
       count(*) FILTER (WHERE orders>0) AS buyers,
       coalesce(sum(orders),0) AS orders,
       coalesce(sum(logins),0) AS logins,
       count(*) FILTER (WHERE logins>0) AS login_users,
       coalesce(sum(registration_sessions),0) AS registration_sessions,
"""
# Columns are generated only from these fixed, public metric names.
_QUERY = (
    _FACTS
    + ",\n".join(
        [f"count(*) FILTER (WHERE joined AND {stage}) AS {stage}" for stage in _STAGES]
        + [
            f"count(*) FILTER (WHERE joined AND signup_day+{d}<:today) AS eligible{d}, "
            f"count(*) FILTER (WHERE joined AND signup_day+{d}<:today AND d{d}) AS retained{d}"
            for d in _RETENTION
        ]
    )
    + " FROM owners"
)


def report(c, *, start: float, end: float, as_of: float, segment: str = "external") -> dict:
    """Windowed counts plus registration outcomes through the current snapshot.

    Call within the reader's transaction. The interval is [start, end) in UTC
    seconds. as_of is the snapshot time, since Agent jobs have no completion
    timestamp. Classifications always use the most recent correction.
    """
    if (
        not all(math.isfinite(v) for v in (start, end, as_of))
        or not 0 <= start < end <= as_of
        or segment not in ("external", "test", "internal", "pending", "all")
    ):
        raise ValueError("Invalid growth interval or segment")
    marker = c.execute(
        "SELECT value FROM schema_metadata WHERE key='login_events_since'"
    ).fetchone()
    lower = float(marker[0]) if marker else end
    if not math.isfinite(lower) or lower < 0:
        raise ValueError("Invalid login coverage")
    since = min(max(lower, start), end)
    coverage = "complete" if since == start else "partial" if since < end else "not_collected"
    query = c.execute(
        _QUERY,
        dict(
            start=start,
            end=end,
            as_of=as_of,
            segment=segment,
            login_start=since,
            today=(int(as_of) + _OFFSET) // _DAY,
            day=_DAY,
            offset=_OFFSET,
        ),
    )
    row = dict(zip((d[0] for d in query.description), query.fetchone(), strict=True))
    size = row["registrations"]
    retention = {}
    for days in _RETENTION:
        eligible = row[f"eligible{days}"]
        retained = row[f"retained{days}"]
        retention[f"d{days}"] = {
            "eligible": eligible,
            "immature": size - eligible,
            "retained": retained if eligible else None,
            "rate": retained / eligible if eligible else None,
        }
    observed = {
        k: row[k] if since < end else None
        for k in ("registration_sessions", "logins", "login_users")
    }
    return {
        "segment": segment,
        "start": start,
        "end": end,
        "as_of": as_of,
        "timezone": "Asia/Shanghai",
        **{k: row[k] for k in ("registrations", "active_users", "buyers", "orders")},
        "login_coverage": coverage,
        "observed_auth": {"start": since, "end": end, **observed},
        **{k: v if coverage == "complete" else None for k, v in observed.items()},
        "conversion": {
            "cohort_size": size,
            **{
                key: {"users": row[key], "rate": row[key] / size if size else None}
                for key in _STAGES
            },
        },
        "retention": retention,
    }
