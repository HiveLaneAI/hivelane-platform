"""Exercise the operator's read-only cohort report against synthetic account activity."""

import sqlite3
from contextlib import closing
from pathlib import Path

from hivelane.infrastructure.migrations.v032_friend_invites import STATEMENTS


def test_invite_metrics_deduplicate_recipients_and_actions():
    with closing(sqlite3.connect(":memory:")) as c:
        for statement in STATEMENTS:
            c.execute(statement)
        for invite in ("one", "two"):
            c.execute(
                """INSERT INTO friend_invites(id,owner,request_id,code_hash,created_at,expires_at)
                   VALUES (:id,:id,:id,:id,10,604810)""",
                {"id": invite},
            )
        c.executemany(
            "INSERT INTO friend_invite_shares VALUES ('one',?,?)", [("native", 3), ("link", 4)]
        )
        c.executemany(
            """INSERT INTO friend_invite_visits
               (invite,viewer,previewed_at,requested_at,accepted_at,outcome)
               VALUES (?,?,?,?,?,?)""",
            [
                ("one", "viewer1", 20, 21, 31, None),
                ("two", "viewer1", 30, 32, 33, None),
                ("one", "viewer2", 20, 21, 604821, None),
                ("one", "viewer3", 24, 25, None, "declined"),
                ("two", "viewer4", 24, None, None, None),
            ],
        )
        sql = Path(__file__).parents[1] / "docs" / "friend-invite-metrics.sql"
        conversion, by_invite = sql.read_text().strip().rstrip(";").split(";")
        c.execute("PRAGMA query_only=ON")
        cohort = {"start": 10, "end": 40}
        assert c.execute(conversion, cohort).fetchall() == [(4, 1, 0.25)]
        assert sorted(c.execute(by_invite, cohort)) == [
            ("one", 10, 7, 3, 3, 2, 1, 302405),
            ("two", 10, 0, 2, 1, 1, 0, 1),
        ]
