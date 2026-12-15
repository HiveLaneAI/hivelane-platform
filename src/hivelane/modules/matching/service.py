import json
import time
from uuid import uuid4

from hivelane.contracts.indexer_v1 import MatchRequest, MatchResult
from hivelane.engines.reference.engine import ReferenceEngine
from hivelane.errors import DomainError
from hivelane.modules.evidence.service import fingerprint
from hivelane.modules.identity.community import Community


def recommendation_fingerprint(view, result):
    """Bind an actionable result to its candidates and the full authorized evidence."""
    candidates = result.get("candidates", [])
    if not candidates:
        return view["fingerprint"]
    agents = {candidate["agent_id"] for candidate in candidates}
    services = {candidate["service_id"] for candidate in candidates}
    # An Indexer can use evidence it does not cite. Keep grant revisions and all
    # authorized records in the check, even when a result cites no evidence IDs.
    return "recommendation:" + fingerprint(
        {
            "agents": [row for row in view["agents"] if row["id"] in agents],
            "services": [row for row in view["services"] if row["id"] in services],
            "evidence": view["evidence"],
        }
    )


def is_current_recommendation(stored, view, result):
    # Existing full-directory snapshots remain subject to their original check.
    return stored == view["fingerprint"] or stored == recommendation_fingerprint(view, result)


class Matching:
    def __init__(self, database, indexers, data):
        self.database = database
        self.indexers = indexers
        self.data = data
        self.reference = ReferenceEngine()

    @staticmethod
    def owned(c, agent_id, session_id):
        row = c.execute(
            "SELECT * FROM matching_sessions WHERE id=? AND agent_id=?", (session_id, agent_id)
        ).fetchone()
        if not row:
            raise DomainError(404, "Matching session not found")
        return dict(row)

    def start(self, principal, data):
        digest = fingerprint(data.model_dump())
        with self.database.connect() as c:
            old = c.execute(
                "SELECT * FROM matching_sessions WHERE agent_id=? AND client_key=?",
                (principal.agent_id, data.client_key),
            ).fetchone()
            if old:
                if old["fingerprint"] != digest:
                    raise DomainError(409, "Matching key reused with different input")
                identifier = old["id"]
            else:
                identifier = None
        if identifier is None:
            engine = self.indexers.resolve(data.engine_id, data.version)
            if engine["endpoint"] and not data.allow_remote:
                raise DomainError(
                    403,
                    "Explicit consent is required to send this request to the selected "
                    "remote provider",
                )
            identifier = str(uuid4())
            with self.database.connect() as c:
                c.execute("BEGIN IMMEDIATE")
                old = c.execute(
                    "SELECT * FROM matching_sessions WHERE agent_id=? AND client_key=?",
                    (principal.agent_id, data.client_key),
                ).fetchone()
                if old:
                    if old["fingerprint"] != digest:
                        raise DomainError(409, "Matching key reused with different input")
                    identifier = old["id"]
                else:
                    c.execute(
                        "INSERT INTO matching_sessions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            identifier,
                            principal.agent_id,
                            principal.account_id,
                            data.engine_id,
                            engine["version"],
                            data.query,
                            data.constraints.model_dump_json(),
                            data.allow_remote,
                            data.client_key,
                            digest,
                            time.time(),
                        ),
                    )
        return self.invoke(principal, identifier, "initial", "")

    def invoke(self, principal, session_id, key, text):
        now = time.time()
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            session = self.owned(c, principal.agent_id, session_id)
            previous = c.execute(
                "SELECT * FROM matching_invocations WHERE session_id=? AND client_key=?",
                (session_id, key),
            ).fetchone()
            if previous:
                if previous["input_text"] != text:
                    raise DomainError(409, "Turn key reused with different input")
                identifier = previous["id"]
                duplicate = True
            else:
                running = c.execute(
                    "SELECT id,lease_until FROM matching_invocations WHERE session_id=? "
                    "AND status='running'",
                    (session_id,),
                ).fetchone()
                if running and running["lease_until"] > now:
                    raise DomainError(409, "An invocation is already running")
                c.execute(
                    "UPDATE matching_invocations SET "
                    "status='failed',error='interrupted',finished_at=? WHERE "
                    "session_id=? AND status='running'",
                    (now, session_id),
                )
                last = c.execute(
                    "SELECT * FROM matching_invocations WHERE session_id=? ORDER BY "
                    "sequence DESC LIMIT 1",
                    (session_id,),
                ).fetchone()
                if key != "initial" and not last:
                    raise DomainError(409, "Start the matching session first")
                if (
                    last
                    and last["status"] == "completed"
                    and json.loads(last["result"])["outcome"] != "clarification"
                ):
                    raise DomainError(
                        409, "Matching is complete; start a new session for a new requirement"
                    )
                sequence = (last["sequence"] + 1) if last else 0
                if sequence >= 20:
                    raise DomainError(409, "Clarification limit reached")
                identifier = str(uuid4())
                duplicate = False
                c.execute(
                    "INSERT INTO "
                    "matching_invocations(id,session_id,client_key,input_text,sequence,st"
                    "atus,started_at,lease_until) VALUES (?,?,?,?,?,'running',?,?)",
                    (identifier, session_id, key, text, sequence, now, now + 45),
                )
        if duplicate:
            return self.get(principal, session_id)
        result = None
        digest = None
        error = None
        try:
            engine = self.indexers.resolve(session["engine_id"], session["version"])
            view = self.data.view(principal.account_id, principal.agent_id, session["engine_id"])
            with self.database.connect() as c:
                turns = [
                    row["input_text"]
                    for row in c.execute(
                        "SELECT input_text FROM matching_invocations WHERE session_id=? "
                        "AND input_text!='' ORDER BY sequence",
                        (session_id,),
                    )
                ]
            request = MatchRequest(
                invocation_id=identifier,
                original_query=session["original_query"],
                turns=turns,
                constraints=json.loads(session["constraints_json"]),
                data=view,
            )
            if engine["endpoint"]:
                result = self.indexers.remote.match(
                    engine["endpoint"],
                    self.indexers.secrets.get(engine["secret_ref"])
                    if engine["secret_ref"]
                    else None,
                    request,
                )
            else:
                with self.database.connect() as c:
                    known_agents = Community.matching_agents(c, principal.account_id)
                result = self.reference.match(request, known_agents)
            result = MatchResult.model_validate(result)
            services = {item["id"]: item for item in view["services"]}
            agents = {item["id"] for item in view["agents"]}
            evidence = {item["id"] for item in view["evidence"]}
            seen = set()
            for candidate in result.candidates:
                service = services.get(candidate.service_id)
                if (
                    not service
                    or candidate.agent_id not in agents
                    or service["agent_id"] != candidate.agent_id
                    or candidate.agent_id in seen
                    or not set(candidate.evidence_ids) <= evidence
                ):
                    raise DomainError(502, "Indexer returned an unauthorized or unknown candidate")
                seen.add(candidate.agent_id)
                deadline = request.constraints.response_seconds
                if deadline and (
                    service["response_seconds"] is None or service["response_seconds"] > deadline
                ):
                    raise DomainError(502, "Indexer violated the requested response constraint")
            # Current policy wins over an earlier snapshot, including during an external call.
            self.indexers.resolve(session["engine_id"], session["version"])
            snapshot = result.model_dump()
            digest = recommendation_fingerprint(view, snapshot)
            current = self.data.view(principal.account_id, principal.agent_id, session["engine_id"])
            if not is_current_recommendation(digest, current, snapshot):
                raise DomainError(
                    409, "Authorized data changed during matching; start a new request"
                )
        except DomainError as exc:
            error = exc.detail
        except Exception:
            error = "Indexer execution failed"
        with self.database.connect() as c:
            c.execute(
                "UPDATE matching_invocations SET "
                "status=?,result=?,view_fingerprint=?,error=?,finished_at=?,lease_until=N"
                "ULL WHERE id=? AND status='running'",
                (
                    "failed" if error else "completed",
                    result.model_dump_json() if result and not error else None,
                    digest,
                    error,
                    time.time(),
                    identifier,
                ),
            )
        return self.get(principal, session_id)

    def get(self, principal, session_id):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            session = self.owned(c, principal.agent_id, session_id)
            c.execute(
                "UPDATE matching_invocations SET "
                "status='failed',error='interrupted',finished_at=? WHERE session_id=? "
                "AND status='running' AND lease_until<?",
                (time.time(), session_id, time.time()),
            )
            rows = [
                dict(row)
                for row in c.execute(
                    "SELECT * FROM matching_invocations WHERE session_id=? ORDER BY sequence",
                    (session_id,),
                )
            ]
        valid = True
        try:
            self.indexers.resolve(session["engine_id"], session["version"])
        except DomainError:
            valid = False
        current = self.data.view(principal.account_id, principal.agent_id, session["engine_id"])
        for item in rows:
            if item["result"]:
                result = json.loads(item["result"])
                if not valid or not is_current_recommendation(
                    item["view_fingerprint"], current, result
                ):
                    item["result"] = None
                    item["status"] = "stale"
                    item["error"] = "Engine or authorized data changed; start a new session"
                else:
                    item["result"] = result
            item.pop("view_fingerprint", None)
        # Indexers see the authorized directory. Return only records named in a current result.
        candidates = [
            candidate
            for invocation in rows
            if invocation["result"]
            for candidate in invocation["result"].get("candidates", [])
        ]
        agents = {candidate["agent_id"] for candidate in candidates}
        services = {candidate["service_id"] for candidate in candidates}
        session.pop("fingerprint", None)
        session["constraints"] = json.loads(session.pop("constraints_json"))
        return {
            "session": session,
            "invocations": rows,
            "catalog": [agent for agent in current["agents"] if agent["id"] in agents],
            "services": [service for service in current["services"] if service["id"] in services],
        }
