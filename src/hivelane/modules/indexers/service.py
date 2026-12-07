import json
import time
from uuid import uuid4

from hivelane.contracts.indexer_v1 import MatchRequest
from hivelane.errors import DomainError


class Indexers:
    def __init__(self, database, remote, secrets):
        self.database = database
        self.remote = remote
        self.secrets = secrets

    @staticmethod
    def owned(c, account_id, engine_id):
        row = c.execute(
            "SELECT * FROM indexer_engines WHERE id=? AND provider_account_id=?",
            (engine_id, account_id),
        ).fetchone()
        if not row:
            raise DomainError(404, "Owned Indexer not found")
        return row

    def list(self, account_id=None):
        with self.database.connect() as c:
            engines = []
            for row in c.execute(
                "SELECT * FROM indexer_engines WHERE status='active' OR "
                "provider_account_id=? ORDER BY id",
                (account_id,),
            ):
                mine = row["provider_account_id"] == account_id and account_id is not None
                versions = []
                for version in c.execute(
                    "SELECT version,capabilities,state,tested,created_at FROM "
                    "indexer_versions WHERE engine_id=? AND (state='published' OR ?) "
                    "ORDER BY created_at DESC",
                    (row["id"], mine),
                ):
                    versions.append(
                        dict(version) | {"capabilities": json.loads(version["capabilities"])}
                    )
                engines.append(dict(row) | {"owned": mine, "versions": versions})
            return engines

    def create(self, account_id, data):
        identifier = str(uuid4())
        with self.database.connect() as c:
            c.execute(
                "INSERT INTO indexer_engines VALUES (?,?,?,?,'active')",
                (identifier, account_id, data.name, data.description),
            )
        return {"id": identifier, **data.model_dump()}

    def add_version(self, account_id, engine_id, data):
        self.remote.validate(data.endpoint)
        key = engine_id + ":" + data.version
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self.owned(c, account_id, engine_id)
            if c.execute(
                "SELECT 1 FROM indexer_versions WHERE engine_id=? AND version=?",
                (engine_id, data.version),
            ).fetchone():
                raise DomainError(409, "Versions are immutable; register a new version")
            if data.token:
                self.secrets.put(key, data.token.get_secret_value())
            c.execute(
                "INSERT INTO indexer_versions VALUES (?,?,?,?,?,'draft',0,?)",
                (
                    engine_id,
                    data.version,
                    data.endpoint,
                    key if data.token else None,
                    json.dumps(data.capabilities),
                    time.time(),
                ),
            )
        return {"engine_id": engine_id, "version": data.version, "state": "draft"}

    def resolve(self, engine_id, version=None, allow_draft=False):
        with self.database.connect() as c:
            row = c.execute(
                "SELECT v.*,e.status,e.provider_account_id,e.name FROM indexer_versions "
                "v JOIN indexer_engines e ON e.id=v.engine_id WHERE e.id=? AND (? IS "
                "NULL OR v.version=?) AND (v.state='published' OR ?) ORDER BY "
                "v.created_at DESC LIMIT 1",
                (engine_id, version, version, allow_draft),
            ).fetchone()
        if not row or row["status"] != "active" or row["state"] == "withdrawn":
            raise DomainError(409, "Indexer version unavailable")
        return dict(row)

    def test(self, account_id, engine_id, version):
        with self.database.connect() as c:
            self.owned(c, account_id, engine_id)
        record = self.resolve(engine_id, version, True)
        request = MatchRequest(
            invocation_id="synthetic-" + str(uuid4()),
            original_query="calculate 23 times 17",
            turns=[],
            data={
                "agents": [
                    {
                        "id": "synthetic-agent",
                        "name": "Synthetic calculator",
                        "expertise": "calculation",
                        "tags": ["calculate"],
                        "sources": [],
                    }
                ],
                "services": [
                    {
                        "id": "synthetic-service",
                        "agent_id": "synthetic-agent",
                        "name": "Calculator",
                        "description": "calculate numbers",
                        "tags": ["calculate"],
                        "response_seconds": 30,
                        "origin": "declared",
                    }
                ],
                "evidence": [],
            },
        )
        result = self.remote.match(
            record["endpoint"],
            self.secrets.get(record["secret_ref"]) if record["secret_ref"] else None,
            request,
        )
        if any(
            item.agent_id != "synthetic-agent" or item.service_id != "synthetic-service"
            for item in result.candidates
        ):
            raise DomainError(502, "Indexer returned an unknown synthetic candidate")
        with self.database.connect() as c:
            c.execute(
                "UPDATE indexer_versions SET tested=1 WHERE engine_id=? AND version=?",
                (engine_id, version),
            )
        return {
            "passed": True,
            "scope": "synthetic protocol round trip; not recommendation quality",
            "result": result.model_dump(),
        }

    def version_state(self, account_id, engine_id, version, state):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self.owned(c, account_id, engine_id)
            row = c.execute(
                "SELECT * FROM indexer_versions WHERE engine_id=? AND version=?",
                (engine_id, version),
            ).fetchone()
            if not row:
                raise DomainError(404, "Version not found")
            if row["state"] == "withdrawn":
                raise DomainError(409, "Withdrawn versions cannot be republished")
            if state == "published" and not row["tested"]:
                raise DomainError(409, "Pass the synthetic contract test first")
            c.execute(
                "UPDATE indexer_versions SET state=? WHERE engine_id=? AND version=?",
                (state, engine_id, version),
            )
        return {"state": state}

    def availability(self, account_id, engine_id, status):
        with self.database.connect() as c:
            self.owned(c, account_id, engine_id)
            c.execute("UPDATE indexer_engines SET status=? WHERE id=?", (status, engine_id))
        return {"status": status}

    def diagnostics(self, account_id, engine_id):
        with self.database.connect() as c:
            self.owned(c, account_id, engine_id)
            return [
                dict(row)
                for row in c.execute(
                    "SELECT i.id,s.version,i.status,i.error,i.started_at,i.finished_at "
                    "FROM matching_invocations i JOIN matching_sessions s ON "
                    "s.id=i.session_id WHERE s.engine_id=? ORDER BY i.started_at DESC "
                    "LIMIT 100",
                    (engine_id,),
                )
            ]
