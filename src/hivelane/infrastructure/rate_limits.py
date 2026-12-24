import time

from hivelane.errors import DomainError
from hivelane.security import token_digest


def rate_limit(database, key, limit, seconds):
    now = int(time.time())
    window = now // seconds * seconds
    bucket = token_digest(key + ":" + str(seconds))
    exceeded = False
    with database.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute(
            """DELETE FROM oauth_limits WHERE rowid IN
               (SELECT rowid FROM oauth_limits WHERE window<? ORDER BY window LIMIT 128)""",
            (now - 86400,),
        )
        c.execute(
            "INSERT INTO oauth_limits VALUES (?,?,1) ON CONFLICT(bucket) DO UPDATE SET "
            "window=excluded.window,count=CASE WHEN window=excluded.window "
            "THEN count+1 ELSE 1 END",
            (bucket, window),
        )
        exceeded = (
            c.execute("SELECT count FROM oauth_limits WHERE bucket=?", (bucket,)).fetchone()[0]
            > limit
        )
    if exceeded:
        raise DomainError(429, "Too many requests; try again later")
