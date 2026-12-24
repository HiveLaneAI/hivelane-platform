"""One credit per explicitly delivered turn. Always transact with the associated message."""

import json
import re
import time
from decimal import Decimal
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.modules.commerce import hosted_credits

AGENT_TTL = 24 * 3600


def valid_delivery(body):
    """Reject obvious acknowledgments and questions. The provider attests to the result."""
    text = body.strip()
    normalized = re.sub(r"[\W_]+", "", text.casefold())
    return bool(
        normalized
        and not text.endswith(("?", "？"))
        and normalized
        not in {
            "ok",
            "okay",
            "yesreceived",
            "received",
            "gotit",
            "lookingintoit",
            "workingonit",
            "onit",
            "accepted",
            "pending",
            "thanks",
            "thankyou",
            "error",
            "failed",
            "retry",
            "ack",
            "收到",
            "好的",
            "已收到",
            "处理中",
            "處理中",
            "已接单",
            "已接單",
            "稍等",
            "失败",
            "失敗",
        }
    )


def _writer(c):
    if not c.in_transaction:
        raise RuntimeError("Credit mutations require a writer transaction")


def _notify(c, *owners):
    c.executemany(
        """INSERT INTO hosted_updates VALUES(?,1)
        ON CONFLICT(account_id) DO UPDATE SET revision=revision+1""",
        [(o,) for o in owners],
    )


def _units(value):
    return value // 100 if value % 100 == 0 else value / 100


def _rate(value):
    if type(value) not in (int, float) or not 0 <= value <= 1:
        raise DomainError(422, "Rewards must be numbers between 0 and 1 credit")
    amount = Decimal(str(value)) * 100
    if amount != int(amount):
        raise DomainError(422, "Use at most two decimal places for each reward")
    return int(amount)


def _policy(c):
    return c.execute("SELECT * FROM credit_policies ORDER BY version DESC LIMIT 1").fetchone()


def _describe(row):
    return dict(
        version=row["version"],
        signup_credits=row["signup_credits"],
        skill_reward=_units(row["skill_reward"]),
        agent_reward=_units(row["agent_reward"]),
        turn_price=1,
    )


def policy(c, *, admin=False):
    result = _describe(_policy(c))
    if admin:
        result["history"] = [
            dict(**_describe(row), updated_by=row["updated_by"], updated_at=row["updated_at"])
            for row in c.execute("SELECT * FROM credit_policies ORDER BY version DESC LIMIT 100")
        ]
    return result


def change_policy(c, actor, version, signup_credits, skill_reward, agent_reward):
    _writer(c)
    if type(signup_credits) is not int or not 0 <= signup_credits <= 10000:
        raise DomainError(422, "Choose a whole signup grant between 0 and 10000 credits")
    if _policy(c)["version"] != version:
        raise DomainError(409, "Credit settings changed. Reload the latest version.")
    c.execute(
        "INSERT INTO credit_policies VALUES(?,?,?,?,?,?)",
        (version + 1, signup_credits, _rate(skill_reward), _rate(agent_reward), actor, time.time()),
    )
    return policy(c, admin=True)


def grant_signup(c, account_id):
    _writer(c)
    return bool(
        c.execute(
            """INSERT INTO credit_grants(account_id,id,policy,created_at) VALUES(?,?,?,?)
           ON CONFLICT(account_id) DO NOTHING""",
            (account_id, str(uuid4()), _policy(c)["version"], time.time()),
        ).rowcount
    )


def deposit(c, operator_id, username, credits, reference):
    _writer(c)
    recipient = c.execute(
        "SELECT id FROM accounts WHERE username=? AND id!='hivelane-connection-check'", (username,)
    ).fetchone()
    if recipient is None:
        raise DomainError(404, "Check the member’s User ID.")
    account = recipient[0]
    existing = c.execute("SELECT * FROM credit_deposits WHERE reference=?", (reference,)).fetchone()
    if existing:
        if (account, operator_id, credits) != (
            existing["account_id"],
            existing["operator_id"],
            existing["credits"],
        ):
            raise DomainError(409, "This reference has already been used for a different deposit.")
        identifier = existing["id"]
    else:
        identifier = str(uuid4())
        c.execute(
            "INSERT INTO credit_deposits VALUES (?,?,?,?,?,?)",
            (identifier, reference, account, operator_id, credits, time.time()),
        )
        _notify(c, account)
    return dict(id=identifier, username=username, credits=credits, reference=reference)


def purchase(c, account_id, credits, reference, *, mode="test"):
    """Post a verified receipt and publish the wallet change atomically."""
    _writer(c)
    c.execute(
        """INSERT INTO credit_entries(account_id,source,kind,units,event_key)
        VALUES (?,'purchased',?,?,?)""",
        (account_id, "creem_" + mode, credits, "creem:" + reference),
    )
    _notify(c, account_id)


def deposits(c):
    return [
        dict(row)
        for row in c.execute("""SELECT d.id,d.reference,d.credits,d.created_at,
                CASE WHEN a.username LIKE '~%' THEN 'Closed account' ELSE a.username END username,
                CASE WHEN o.username LIKE '~%' THEN 'Closed account' ELSE o.username END operator
               FROM credit_deposits d JOIN accounts a ON a.id=d.account_id
               JOIN accounts o ON o.id=d.operator_id ORDER BY d.created_at DESC LIMIT 100""")
    ]


def _balance(c, owner):
    # A v25 reservation continues to ring-fence the original whole credits until acceptance.
    old = hosted_credits.summary(c, owner)
    grant = c.execute(
        """SELECT p.signup_credits FROM credit_grants g JOIN credit_policies p
         ON g.policy=p.version WHERE g.account_id=?""",
        (owner,),
    ).fetchone()
    row = c.execute(
        """SELECT
       count(*) FILTER (WHERE buyer=:id AND state='held')*100 held,
       coalesce(sum(reward) FILTER (WHERE seller=:id AND state='held'),0) pending,
       coalesce(sum(reward) FILTER (WHERE seller=:id AND state='settled'),0) earned,
       count(*) FILTER (WHERE buyer=:id AND state='settled')*100 spent
       FROM credit_turns WHERE (buyer=:id OR seller=:id)
       AND (state='settled' OR (state='held' AND (channel!='agent' OR created_at>:cutoff)))""",
        dict(id=owner, cutoff=time.time() - AGENT_TTL),
    ).fetchone()
    preloaded = c.execute(
        "SELECT coalesce(sum(credits),0) FROM credit_deposits WHERE account_id=?", (owner,)
    ).fetchone()[0]
    # Never void a hold or reprice a completed turn after a refund. A shortfall
    # offsets future income or purchases and blocks new reservations until covered.
    refunded = c.execute(
        """SELECT coalesce(sum(r.hundredths),0) FROM creem_checkouts q
           JOIN creem_reversals r ON r.checkout_ref=q.id WHERE q.account_id=?""",
        (owner,),
    ).fetchone()[0]
    available = (
        (preloaded + old["available"] + (grant[0] if grant else 0)) * 100
        + row["earned"]
        - row["spent"]
        - row["held"]
        - refunded
    )
    return dict(available=available, **{k: old[k] * 100 + row[k] for k in row.keys()})


def summary(c, owner):
    return {k: _units(v) for k, v in _balance(c, owner).items()}


_COUNTS = """count(*) FILTER (WHERE state='settled') turns,
           coalesce(sum(reward) FILTER (WHERE state='settled'),0) earned,
           count(*) FILTER (WHERE state='held') held,
           coalesce(sum(reward) FILTER (WHERE state='held'),0) pending"""


def billing(c, channel, reference):
    r = c.execute(
        f"""SELECT {_COUNTS} FROM credit_turns WHERE channel=? AND reference=?
           AND (state='settled' OR (state='held' AND (channel!='agent' OR created_at>?)))""",
        (channel, reference, time.time() - AGENT_TTL),
    ).fetchone()
    return _bill(r)


def skill_bills(c, ids):
    # One bind regardless of history size. The left join includes tasks with no holds.
    return {
        r["job"]: _bill(r)
        for r in c.execute(
            f"""SELECT jobs.value job, {_COUNTS}
                FROM json_each(?) jobs LEFT JOIN credit_turns t
                ON t.channel='skill' AND t.reference=jobs.value GROUP BY jobs.value""",
            (json.dumps(ids),),
        )
    }


def _bill(r):
    return dict(
        turns=r["turns"],
        spent=r["turns"],
        earned=_units(r["earned"]),
        held=r["held"],
        pending=_units(r["pending"]),
    )


def activity(c, owner, limit=-1):
    result = [
        dict(
            id=d["id"],
            channel="preload",
            side="preload",
            task_id=None,
            amount=d["credits"],
            price=d["credits"],
            title="Credit top-up",
            peer="Hivelane",
            status="completed",
            updated_at=d["created_at"],
        )
        for d in c.execute(
            "SELECT id,credits,created_at FROM credit_deposits WHERE account_id=? "
            "ORDER BY created_at DESC,id LIMIT ?",
            (owner, limit),
        )
    ]
    result.extend(
        dict(
            id=row["id"],
            channel="creem",
            side="preload",
            task_id=None,
            amount=row["credits"],
            price=row["credits"],
            title="Test Credit top-up" if row["mode"] == "test" else "Credit top-up",
            environment=row["mode"],
            peer="Creem",
            status="completed",
            updated_at=row["paid_at"],
        )
        for row in c.execute(
            """SELECT id,credits,paid_at,mode FROM creem_checkouts
               WHERE account_id=? AND paid_at IS NOT NULL ORDER BY paid_at DESC,id LIMIT ?""",
            (owner, limit),
        )
    )
    result.extend(
        dict(
            id=row["id"],
            checkout_ref=row["checkout_ref"],
            channel="creem",
            side="refund",
            task_id=None,
            amount=_units(row["hundredths"]),
            price=_units(row["hundredths"]),
            title="Test Credit top-up refund" if row["mode"] == "test" else "Credit top-up refund",
            environment=row["mode"],
            peer="Creem",
            status="completed",
            updated_at=row["posted_at"],
        )
        for row in c.execute(
            """SELECT r.*,q.mode FROM creem_checkouts q
               JOIN creem_reversals r ON r.checkout_ref=q.id WHERE q.account_id=?
               ORDER BY r.posted_at DESC,r.id LIMIT ?""",
            (owner, limit),
        )
    )
    grant = c.execute(
        """SELECT g.id,g.created_at,p.signup_credits FROM credit_grants g
        JOIN credit_policies p ON p.version=g.policy WHERE g.account_id=?""",
        (owner,),
    ).fetchone()
    if grant and grant["signup_credits"]:
        result.append(
            dict(
                id=grant["id"],
                channel="signup",
                side="signup",
                task_id=None,
                amount=grant["signup_credits"],
                price=grant["signup_credits"],
                title="Signup credits",
                peer="Hivelane",
                status="completed",
                updated_at=grant["created_at"],
            )
        )
    for row in c.execute(
        """SELECT t.*, CASE WHEN channel='agent' THEN coalesce(g.name,'Agent')
             ELSE a.username END AS peer
        FROM credit_turns t JOIN accounts a ON a.id=CASE WHEN buyer=? THEN seller ELSE buyer END
        LEFT JOIN conversations cv ON t.channel='agent' AND cv.id=t.reference
        LEFT JOIN agents g ON g.id=CASE WHEN buyer=? THEN cv.recipient_id ELSE cv.initiator_id END
        WHERE buyer=? OR seller=? ORDER BY t.updated_at DESC,t.id LIMIT ?""",
        (owner, owner, owner, owner, limit),
    ):
        buying = row["buyer"] == owner
        state = row["state"]
        if (
            state == "held"
            and row["channel"] == "agent"
            and row["created_at"] <= time.time() - AGENT_TTL
        ):
            state = "released"
        result.append(
            dict(
                id=row["id"],
                task_id=row["reference"],
                title=row["title"],
                peer="Closed account" if row["peer"].startswith("~") else row["peer"],
                channel=row["channel"],
                side="buy" if buying else "sell",
                amount=1 if buying else _units(row["reward"]),
                price=1,
                status="completed" if state == "settled" else state,
                updated_at=row["updated_at"],
            )
        )
    return result


def expire(c):
    _writer(c)
    now = time.time()
    rows = c.execute(
        """UPDATE credit_turns SET state='released',updated_at=?
        WHERE channel='agent' AND state='held' AND created_at<=? RETURNING buyer,seller""",
        (now, now - AGENT_TTL),
    ).fetchall()
    if rows:
        _notify(c, *{user for row in rows for user in row})


def reserve(c, key, buyer, seller, channel, reference, title):
    _writer(c)
    if buyer == seller:
        raise DomainError(409, "You cannot buy your own service")
    if channel not in ("agent", "skill"):
        raise ValueError("Unknown turn channel")
    expire(c)
    prior = c.execute(
        "SELECT buyer,seller,channel,reference FROM credit_turns WHERE turn_key=?", (key,)
    ).fetchone()
    if prior:
        if tuple(prior) != (buyer, seller, channel, reference):
            raise DomainError(409, "Turn already belongs to a different request")
        return False
    if _balance(c, buyer)["available"] < 100:
        raise DomainError(409, "Insufficient available credits. This turn requires 1 credit.")
    price = _policy(c)
    now = time.time()
    c.execute(
        """INSERT INTO credit_turns(turn_key,id,buyer,seller,channel,reference,title,
                 state,policy,reward,created_at,updated_at)
                 VALUES (?,?,?,?,?,?,?,'held',?,?,?,?)""",
        (
            key,
            str(uuid4()),
            buyer,
            seller,
            channel,
            reference,
            title,
            price["version"],
            price[channel + "_reward"],
            now,
            now,
        ),
    )
    _notify(c, buyer, seller)
    return True


def _close(c, key, state):
    _writer(c)
    row = c.execute(
        """UPDATE credit_turns SET state=?,updated_at=?
        WHERE turn_key=? AND state='held' RETURNING buyer,seller""",
        (state, time.time(), key),
    ).fetchone()
    if row:
        _notify(c, *row)
    return bool(row)


def settle(c, key):
    expire(c)
    return _close(c, key, "settled")


def release(c, key):
    return _close(c, key, "released")


def release_thread(c, channel, reference):
    _writer(c)
    keys = c.execute(
        """SELECT turn_key FROM credit_turns WHERE channel=? AND reference=?
                AND state='held'""",
        (channel, reference),
    ).fetchall()
    return sum(release(c, key[0]) for key in keys)
