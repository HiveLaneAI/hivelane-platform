import json
import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.modules.evidence.service import Evidence, fingerprint


class AuthorizedData:
    """Public service catalog plus the requester's explicitly granted evidence only.

    This first contract never discloses a candidate owner's private source records.
    One grant covers this engine's matching and returning explanations to its data owner.
    """

    def __init__(self, database, catalog):
        self.database = database
        self.catalog = catalog

    def grants(self, account_id):
        with self.database.connect() as c:
            return [
                dict(row) | {"fields": json.loads(row["fields"])}
                for row in c.execute(
                    "SELECT * FROM data_grants WHERE account_id=? ORDER BY id", (account_id,)
                )
            ]

    def grant(self, account_id, data):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            connection = Evidence.owned(c, account_id, data.connection_id)
            if not connection["active"]:
                raise DomainError(409, "Source connection revoked")
            if not c.execute(
                "SELECT 1 FROM indexer_engines WHERE id=?", (data.engine_id,)
            ).fetchone():
                raise DomainError(404, "Indexer not found")
            c.execute(
                "INSERT INTO data_grants VALUES (?,?,?,?,?,'matching',1,?) ON "
                "CONFLICT(connection_id,engine_id) DO UPDATE SET "
                "fields=excluded.fields,active=1,created_at=excluded.created_at",
                (
                    str(uuid4()),
                    account_id,
                    data.connection_id,
                    data.engine_id,
                    json.dumps(sorted(set(data.fields))),
                    time.time(),
                ),
            )
        return {"granted": True}

    def revoke(self, account_id, identifier):
        with self.database.connect() as c:
            if not c.execute(
                "UPDATE data_grants SET active=0 WHERE id=? AND account_id=?",
                (identifier, account_id),
            ).rowcount:
                raise DomainError(404, "Grant not found")
        return {"revoked": True}

    def view(self, account_id, agent_id, engine_id):
        # Audience-limited listings never leave the server for external Indexers.
        data = self.catalog.matching_catalog(
            agent_id, viewer_id=account_id if engine_id == "reference" else None
        )
        evidence = []
        with self.database.connect() as c:
            rows = c.execute(
                "SELECT r.*,s.provider,s.namespace,s.generation,g.fields,g.id AS "
                "grant_id,g.created_at AS grant_revision,i.external_id "
                "FROM source_records r JOIN source_connections s "
                "ON s.id=r.connection_id JOIN data_grants g ON g.connection_id=s.id JOIN "
                "external_identities i ON i.id=r.external_identity_id WHERE "
                "s.account_id=? AND g.account_id=? AND g.engine_id=? AND g.active=1 AND "
                "s.active=1 AND r.deleted=0 AND (s.agent_id IS NULL OR s.agent_id=?) "
                "ORDER BY r.id",
                (account_id, account_id, engine_id, agent_id),
            )
            for row in rows:
                fields = json.loads(row["fields"])
                item = {
                    "id": row["id"],
                    "source": row["provider"],
                    "namespace": row["namespace"],
                    "version": row["version"],
                    "observed_at": row["observed_at"],
                    "verification": "owner_imported",
                    "grant_id": row["grant_id"],
                    "grant_revision": row["grant_revision"],
                    "generation": row["generation"],
                }
                if "claims" in fields:
                    item["claims"] = json.loads(row["claims"])
                elif selected := [
                    field.removeprefix("claims.") for field in fields if field.startswith("claims.")
                ]:
                    claims = json.loads(row["claims"])
                    item["claims"] = {key: claims[key] for key in selected if key in claims}
                if "relations" in fields:
                    item["relations"] = json.loads(row["relations"])
                if "external_identity" in fields:
                    item["external_identity"] = row["external_id"]
                evidence.append(item)
        data["evidence"] = evidence
        data["fingerprint"] = fingerprint(data)
        return data
