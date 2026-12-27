"""Operator growth statistics on a fully migrated SQLite database."""

import time
from datetime import datetime
from uuid import uuid4

import pytest
from conftest import start_conversation

from hivelane.db import Database
from hivelane.modules.ops.growth import report

DAY = 86400
BASE = datetime.fromisoformat("2026-01-10T00:00:00+08:00").timestamp()


@pytest.fixture
def db(tmp_path):
    platform = Database(tmp_path / "growth.sqlite3")
    platform.initialize()
    with platform.connect() as c:
        c.execute("UPDATE schema_metadata SET value=? WHERE key='login_events_since'", (str(BASE),))
        yield c


def account(db, who, at=BASE):
    db.execute(
        "INSERT INTO accounts(id,username,created_at,password_hash) VALUES(?,?,?,'fixture')",
        (who, who, at),
    )
    db.execute("INSERT INTO agents(id,account_id,name) VALUES(?,?,?)", (who, who, who))


def match(db, who, at):
    db.execute(
        """INSERT INTO matching_sessions
           VALUES(?,?,?,'reference','1.0.0','fixture','{}',0,?,'fixture',?)""",
        (str(uuid4()), who, who, str(uuid4()), at),
    )


def window(db, *, start=BASE, end=BASE + DAY, as_of=BASE + 31 * DAY, segment="all"):
    return report(db, start=start, end=end, as_of=as_of, segment=segment)


def test_exact_china_days_have_per_day_maturity_and_activity_not_login(db):
    account(db, "a", BASE + DAY - 0.2)
    account(db, "b")
    account(db, "c", BASE + DAY)
    for offset in (1, 1.5, 6.99, 30):
        match(db, "a", BASE + DAY * offset)
    match(db, "b", BASE + DAY * 8)
    db.execute(
        "INSERT INTO requests VALUES('1','b','post','test','closed',?,?)",
        (BASE + DAY * 7, BASE + DAY * 7),
    )
    db.execute("INSERT INTO login_event VALUES('2','b','login','password',?)", (BASE + DAY,))
    early = window(db, as_of=BASE + 2 * DAY - 0.01)
    assert early["registrations"] == 2
    assert early["active_users"] == 0
    assert early["conversion"]["matched"] == {"users": 1, "rate": 0.5}
    assert early["retention"]["d1"] == dict(eligible=0, retained=None, rate=None, immature=2)
    mature = window(db)
    assert mature["conversion"]["active"]["users"] == 2
    for key in ("d1", "d7", "d30"):
        assert mature["retention"][key] == dict(eligible=2, retained=1, rate=0.5, immature=0)
    partial = window(db, end=BASE + 2 * DAY, as_of=BASE + 2 * DAY)
    assert partial["retention"]["d1"] == dict(eligible=2, retained=1, rate=0.5, immature=1)
    assert partial["conversion"]["matched"]["users"] == 1
    assert window(db, as_of=BASE + 29 * DAY)["retention"]["d30"]["rate"] is None


def test_login_window_is_explicitly_covered_and_distinguishes_zero_from_unknown(db):
    account(db, "a")
    for n, (kind, when) in enumerate(
        [("registration_session", 0), ("login", 1), ("login", 2), ("login", DAY)]
    ):
        db.execute(
            "INSERT INTO login_event VALUES(?, 'a',?,'email',?)", (str(n), kind, BASE + when)
        )
    complete = window(db)
    assert complete["login_coverage"] == "complete"
    assert complete["logins"] == 2 and complete["login_users"] == 1
    assert complete["registration_sessions"] == 1 and complete["active_users"] == 0
    assert window(db, start=BASE + 3)["logins"] == 0
    partial = window(db, start=BASE - 1)
    assert partial["login_coverage"] == "partial" and partial["logins"] is None
    unknown = window(db, start=BASE - 1, end=BASE)
    assert unknown["login_coverage"] == "not_collected"
    assert unknown["logins"] is unknown["login_users"] is None
    assert unknown["conversion"]["ordered"]["rate"] is None


def test_hosted_activity_excludes_questions_system_and_failed_revisions(db):
    account(db, "buyer")
    account(db, "author", BASE - 1)
    db.execute(
        """INSERT INTO hosted_skills(id,owner,filename,updated_at)
                  VALUES('s','author','SKILL.md',?)""",
        (BASE,),
    )
    db.execute(
        """INSERT INTO hosted_tasks(id,service_id,buyer,seller,title,price,created_at,
                  updated_at,status) VALUES('t','s','buyer','author','title',1,?,?,'completed')""",
        (BASE + 1, BASE + DAY),
    )
    for role, kind, offset in [
        ("buyer", None, 1),
        ("buyer", None, 2),
        ("worker", "question", DAY),
        ("system", None, DAY + 2),
        ("worker", "delivery", DAY + 3),
    ]:
        db.execute(
            """INSERT INTO hosted_messages(task_id,role,kind,body,created_at)
                      VALUES('t',?,?,'~private~',?)""",
            (role, kind, BASE + offset),
        )
    for n, state in enumerate(("released", "settled", "settled")):
        db.execute(
            """INSERT INTO credit_turns VALUES(?,?,'skill','t','title',
                      'buyer','author',1,40,?,?,?)""",
            (str(n), str(n), state, BASE + 1, BASE + DAY + n),
        )
    db.execute("PRAGMA query_only=ON")
    out = window(db)
    assert out["registrations"] == out["active_users"] == out["orders"] == out["buyers"] == 1
    assert out["retention"]["d1"]["retained"] == 0
    assert out["conversion"]["matched"]["users"] == 0
    for key in ("ordered", "delivered", "completed"):
        assert out["conversion"][key] == dict(users=1, rate=1)
    assert out["conversion"]["paid"]["users"] == 0
    assert "~private~" not in str(out) and "author" not in str(out)
    assert window(db, start=BASE + DAY, end=BASE + 2 * DAY)["active_users"] == 0


def test_agent_orders_exclude_general_threads_and_worker_notifications(pilot):
    from test_worker_authorization import publish, send

    client, people, database = pilot
    start_conversation(client, people, key="unrelated")
    service = publish(client, people["bob"])
    thread = send(client, people, service_id=service).json()["conversation"]["id"]
    worker = people["bob"]["agent"]
    request = client.get("/api/agent/inbox", headers=worker).json()["messages"]
    item = next(x for x in request if x["conversation_id"] == thread)
    client.post(
        "/api/agent/replies",
        headers=worker,
        json={
            "request_id": item["request_id"],
            "result": "There are 25 cartons.",
            "kind": "delivery",
        },
    ).raise_for_status()
    client.post(
        f"/api/conversations/{thread}/decision",
        headers=people["alice"]["owner"],
        json={"decision": "complete"},
    ).raise_for_status()
    now = time.time()
    with database.connect() as c:
        o = window(c, start=0, end=now, as_of=now)
        assert o["active_users"] == o["orders"] == o["buyers"] == 1
        for k in ("ordered", "delivered", "completed"):
            assert o["conversion"][k]["users"] == 1


def test_paid_conversion_excludes_test_checkouts_deposits_and_unposted_receipts(db):
    for who in ("free", "card", "refunded", "sandbox", "review"):
        account(db, who)
    db.execute("INSERT INTO credit_deposits VALUES('d','ref','free','free',100,?)", (BASE,))
    for who in ("card", "refunded", "sandbox", "review"):
        mode = "test" if who == "sandbox" else "live"
        db.execute(
            """INSERT INTO creem_checkouts
          (id,account_id,request_key,pack,product,price_cents,credits,created_at,
           checkout_id,checkout_url,order_id,transaction_id,event_id,paid_at,mode,paid_total,paid_currency)
          VALUES(?,?,'request','pack','product',500,50,?,?,?, ?,?,?, ?,?,?,?)""",
            (
                who,
                who,
                BASE,
                who,
                "https://fixture.invalid/" + who,
                *(
                    (None, None, None, None, mode, None, None)
                    if who == "review"
                    else (who, who, who, BASE + DAY, mode, 500, "USD")
                ),
            ),
        )
    db.execute(
        """INSERT INTO creem_payment_review VALUES('review','closed_account','review',
                  'review','review','review',500,'USD',?)""",
        (BASE + DAY,),
    )
    for who, amount in (("card", 100), ("refunded", 500)):
        db.execute(
            """INSERT INTO creem_refunds VALUES(?,?,'live',?,?,?,500,'USD',?)""",
            (who, "refund-" + who, who, who, amount, BASE + 2 * DAY),
        )
        db.execute(
            "INSERT INTO creem_reversals VALUES(?,?,?,?,?)",
            (who, who, who, amount * 10, BASE + 2 * DAY),
        )
    assert window(db, as_of=BASE + DAY)["conversion"]["paid"]["users"] == 0
    cohort = window(db)["conversion"]
    assert cohort["paid"] == dict(users=2, rate=0.4)
    assert cohort["net_paid"] == dict(users=1, rate=0.2)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"start": -1},
        {"end": float("nan")},
        {"as_of": float("inf")},
        {"end": BASE},
        {"as_of": BASE},
        {"segment": "unknown"},
    ],
)
def test_invalid_report_window_or_segment(db, kwargs):
    with pytest.raises(ValueError):
        window(db, **kwargs)


def test_latest_classification_controls_all_history_pending_default_and_closed_accounts(db):
    for who in ("buyer", "staff", "guest", "test", "!bot", "hivelane-connection-check"):
        account(db, who)
        match(db, who, BASE + 1)
        match(db, who, BASE + DAY)
        db.execute("INSERT INTO login_event VALUES(?,?,'login','email',?)", (who, who, BASE + 1))

    def label(who, version, segment):
        db.execute(
            """INSERT INTO classification
          (account_id,version,segment,changed_at,admin_id,batch_id,reason_code)
          VALUES(?,?,?,?, 'staff',?,?)""",
            (
                who,
                version,
                segment,
                BASE + DAY * 2,
                str(uuid4()),
                "initial" if version == 1 else "correction",
            ),
        )

    label("buyer", 1, "external")
    label("staff", 1, "internal")
    label("test", 1, "external")
    assert window(db, segment="external")["active_users"] == 2
    label("test", 2, "test")
    db.execute("UPDATE accounts SET username='~closed_id' WHERE id='test'")
    default = report(db, start=BASE, end=BASE + DAY, as_of=BASE + DAY * 4)
    assert default == window(db, segment="external", as_of=BASE + DAY * 4)
    for segment in ("external", "pending", "internal", "test", "all"):
        out = window(db, segment=segment)
        count = 4 if segment == "all" else 1
        assert out["active_users"] == out["registrations"] == out["login_users"] == count
        assert out["conversion"]["matched"]["users"] == out["retention"]["d1"]["retained"] == count


def test_window_counts_returning_owners_without_attributing_them_to_new_cohort(db):
    account(db, "returning", BASE - DAY)
    account(db, "new")
    match(db, "returning", BASE - 1)
    match(db, "returning", BASE)
    match(db, "returning", BASE + 1)
    match(db, "new", BASE + DAY)
    match(db, "new", BASE + DAY * 7)
    snap = window(db, as_of=BASE + DAY)
    assert snap["active_users"] == 1
    assert snap["conversion"]["cohort_size"] == 1
    assert snap["conversion"]["active"] == dict(users=0, rate=0)
    later = window(db)
    assert later["active_users"] == 1
    assert later["conversion"]["active"] == dict(users=1, rate=1)
    assert later["retention"]["d1"]["retained"] == 1
    assert later["retention"]["d7"]["retained"] == 1
    assert later["retention"]["d30"]["rate"] == 0
