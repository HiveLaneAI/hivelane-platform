"""Hosted skills belong to accounts, regardless of linked Agent identities."""

import json
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from uuid import uuid4

from cryptography.fernet import Fernet

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.commerce import turns
from hivelane.modules.hosted import fleet, runner, tasks
from hivelane.modules.hosted.package import read_skill
from hivelane.modules.identity.service import Auth

MAX_SKILLS = 32
UPLOADS_PER_HOUR = 60
FIELDS = (
    "id,filename,title,offer,needs,price,status,worker_id,"
    "CASE WHEN worker_id IS NULL THEN 'local' ELSE 'kiro' END AS runtime"
)


@dataclass(frozen=True)
class OwnerSession:
    account_id: str
    digest: str = field(repr=False)


def owned(c, owner, identifier):
    row = c.execute(
        f"SELECT {FIELDS} FROM hosted_skills WHERE id=? AND owner=? AND status!='deleted'",
        (identifier, owner),
    ).fetchone()
    if not row:
        raise DomainError(404, "Skill not found")
    return dict(row)


def revision(c, owner):
    row = c.execute("SELECT revision FROM hosted_updates WHERE account_id=?", (owner,)).fetchone()
    return row[0] if row else 0


class Hosted:
    def __init__(self, database, settings):
        self.database = database
        self.settings = settings
        self.cipher = Fernet(settings.hosted_skill_key) if settings.hosted_skill_key else None
        self.enabled = self.cipher is not None
        self.runtime = ("kiro" if settings.hosted_fleet_url else "local") if self.enabled else None
        self.runtimes = {
            "kiro": bool(settings.hosted_fleet_url),
            "local": bool(settings.hosted_model),
        }
        self.check_fleet = self.runtimes["kiro"] and settings.worker_availability == "enforce"
        self.loop = None

    async def run(self, stopped):
        await runner.run(self, stopped)

    @contextmanager
    def _write(self, session: OwnerSession):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            principal = Auth.authenticate_digest(c, session.digest)
            if (
                principal.kind != "owner"
                or principal.account_id != session.account_id
                or principal.must_change_password
                or principal.username.startswith("~")
            ):
                raise DomainError(401, "Sign in again to continue.")
            yield c

    def directory(self):
        if not self.enabled:
            return {"services": []}
        ready = None
        if self.check_fleet:
            with self.database.connect() as c:
                assignments = dict(
                    c.execute(
                        """SELECT id,worker_id FROM hosted_skills
                           WHERE status='published' AND worker_id IS NOT NULL
                           ORDER BY updated_at DESC,id"""
                    )
                )
            ready = fleet.ready(self.settings, assignments)
        # Re-read publication state and assignment after network I/O.
        with self.database.connect() as c:
            rows = c.execute(
                """SELECT s.id,s.title,s.offer,s.needs,s.price,s.updated_at,a.username AS author,
                          s.worker_id,
                          CASE WHEN s.worker_id IS NULL THEN 'local' ELSE 'kiro' END AS runtime
                   FROM hosted_skills s JOIN accounts a ON a.id=s.owner
                   WHERE s.status='published'
                   AND CASE WHEN s.worker_id IS NULL THEN :local ELSE :kiro END
                   ORDER BY s.updated_at DESC,s.id""",
                self.runtimes,
            )
            return {"services": [tasks.listing(r) for r in rows if tasks.available(r, ready)]}

    def revision(self, owner):
        with self.database.connect() as c:
            return revision(c, owner)

    def credit_update(self, owner):
        with self.database.connect() as c:
            c.execute("BEGIN")
            return dict(
                account_id=owner,
                revision=revision(c, owner),
                available_credits=turns.summary(c, owner)["available"],
            )

    def workspace(self, owner):
        with self.database.connect() as c:
            c.execute("BEGIN")
            skills = [
                dict(r)
                for r in c.execute(
                    f"""SELECT {FIELDS} FROM hosted_skills
                WHERE owner=? AND status!='deleted' ORDER BY updated_at DESC""",
                    (owner,),
                )
            ]
            items = [
                tasks.item(c, r, owner)
                for r in c.execute(
                    tasks.TASKS + " WHERE t.buyer=? OR t.seller=? ORDER BY t.updated_at DESC",
                    (owner, owner),
                )
            ]
            wallet = turns.summary(c, owner)
            wallet["activity"] = turns.activity(c, owner) + [
                {k: r[k] for k in ("id", "side", "price", "title", "status", "updated_at")}
                for r in items
                if "billing" not in r
            ]
            wallet["activity"].sort(key=lambda row: row["updated_at"], reverse=True)
            return dict(
                account_id=owner,
                enabled=self.enabled,
                runtime=self.runtime,
                policy=turns.policy(c),
                revision=revision(c, owner),
                skills=skills,
                tasks=items,
                wallet=wallet,
            )

    def upload(self, session: OwnerSession, filename, raw):
        if not self.enabled:
            raise DomainError(503, "Hosted work is disabled")
        identifier = str(uuid4())
        owner = session.account_id
        rate_limit(self.database, "hosted-upload:" + owner, UPLOADS_PER_HOUR, 3600)
        text, files = read_skill(filename, raw)
        # Older runners require 'text'. They must fail closed on a new multi-file tree.
        content = {"bundle": {"skill": text, "files": files}} if files else {"text": text}
        payload = dict(id=identifier, owner=owner, **content)
        sealed = self.cipher.encrypt(json.dumps(payload, ensure_ascii=False).encode())
        # Recheck identity and quota on both sides of I/O, with no outstanding write lock.
        if self.settings.hosted_fleet_url:
            with self._write(session) as c:
                self._capacity(c, owner)
        worker = fleet.assign(self.settings, identifier, files=files)
        with self._write(session) as c:
            self._capacity(c, owner)
            c.execute(
                "INSERT INTO hosted_skills(id,owner,filename,cipher,updated_at,price,worker_id)"
                " VALUES(?,?,?,?,?,1,?)",
                (identifier, owner, filename, sealed, time.time(), worker),
            )
            tasks.notify(c, owner)
            return owned(c, owner, identifier)

    @staticmethod
    def _capacity(c, owner):
        count = c.execute(
            "SELECT count(*) FROM hosted_skills WHERE owner=? AND status!='deleted'", (owner,)
        ).fetchone()[0]
        if count >= MAX_SKILLS:
            raise DomainError(409, "Skill limit reached. Remove an unused skill first.")

    def edit(self, session: OwnerSession, identifier, data):
        owner = session.account_id
        publishing = data.status == "published"
        assigned = None
        if publishing and data.consent and self.settings.hosted_fleet_url:
            with self._write(session) as c:
                old = owned(c, owner, identifier)
            if old["worker_id"] is None:
                assigned = fleet.assign(self.settings, identifier)
        with self._write(session) as c:
            previous = owned(c, owner, identifier)
            if publishing and previous["worker_id"] and not self.settings.hosted_fleet_url:
                raise DomainError(503, "Kiro is currently unavailable")
            if publishing and not self.enabled:
                raise DomainError(503, "Hosted work is disabled")
            if publishing and not data.consent:
                raise DomainError(
                    409, "Confirm the public listing and permission to host this skill"
                )
            if previous["status"] == "draft" and data.status == "paused":
                raise DomainError(409, "Only a published service can be paused")
            if previous["status"] != "draft" and data.status == "draft":
                raise DomainError(409, "Pause a published service instead")
            now = time.time()
            c.execute(
                """UPDATE hosted_skills SET title=?,offer=?,needs=?,price=?,status=?,updated_at=?,
                    published_at=coalesce(?,published_at),
                    worker_id=coalesce(worker_id,?) WHERE id=?""",
                (
                    data.title,
                    data.offer,
                    data.needs,
                    data.price,
                    data.status,
                    now,
                    now if publishing else None,
                    assigned,
                    identifier,
                ),
            )
            tasks.notify(c, owner)
            return owned(c, owner, identifier)

    def delete(self, session: OwnerSession, identifier):
        owner = session.account_id
        with self._write(session) as c:
            skill = owned(c, owner, identifier)
            if (
                skill["status"] == "published"
                or c.execute(
                    """SELECT 1 FROM hosted_tasks t
                WHERE t.service_id=?
                AND t.status IN ('requested','accepted','needs_input','delivered')""",
                    (identifier,),
                ).fetchone()
            ):
                raise DomainError(409, "Pause this service and finish all open tasks first")
            c.execute(
                """UPDATE hosted_skills SET status='deleted',cipher=NULL,filename='',
                    title='',offer='',needs='',updated_at=? WHERE id=?""",
                (time.time(), identifier),
            )
            tasks.notify(c, owner)
            return {"deleted": True}

    def detail(self, owner, job):
        with self.database.connect() as c:
            c.execute("BEGIN")
            return tasks.detail(c, owner, job)

    def command(self, session: OwnerSession, job, data):
        owner = session.account_id
        ready = None
        if job is None and self.check_fleet:
            assignments = {}
            with self._write(session) as c:
                if not tasks.receipt(c, owner, data):
                    service = tasks.offering(c, owner, data, self.runtimes)
                    if service["worker_id"] is not None:
                        assignments[service["id"]] = service["worker_id"]
            ready = fleet.ready(self.settings, assignments)
        # A concurrent retry wins even if Fleet went down during this probe.
        # Revalidate session, quote, publication and exact assignment under the write lock.
        with self._write(session) as c:
            result = tasks.command(c, owner, job, data, self.runtimes, ready=ready)
        if result["status"] == "accepted" and self.loop:
            self.loop.call_soon_threadsafe(self.wakeup.set)
        return result
