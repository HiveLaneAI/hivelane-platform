import hashlib
import json
import time
from uuid import uuid4

from hivelane.connectors.registry import ENABLED_CONNECTORS
from hivelane.errors import DomainError


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def describe_source(source, connectors):
    provider = source["provider"]
    connector = connectors.get(provider)
    if connector is not None:
        return {**source, "connector": connector.connector_id}
    if provider in ENABLED_CONNECTORS:
        return {**source, "connector": None}
    return {
        **source,
        "connector": "github-contributions-v1" if provider == "github" else "manual-v1",
    }


class Evidence:
    def __init__(self, database, connectors):
        self.database = database
        self.connectors = connectors

    @staticmethod
    def owned(c, account_id, identifier):
        row = c.execute(
            "SELECT * FROM source_connections WHERE id=? AND account_id=?", (identifier, account_id)
        ).fetchone()
        if not row:
            raise DomainError(404, "Source connection not found")
        return row

    def connections(self, account_id):
        with self.database.connect() as c:
            return [
                describe_source(dict(row), self.connectors)
                for row in c.execute(
                    "SELECT s.*,p.enabled AS automatic_sync_enabled FROM source_connections s "
                    "LEFT JOIN connector_sync_settings p ON p.connection_id=s.id "
                    "WHERE s.account_id=? ORDER BY s.id",
                    (account_id,),
                )
            ]

    def create(self, account_id, data):
        identifier = str(uuid4())
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if (
                data.agent_id
                and not c.execute(
                    "SELECT 1 FROM agents WHERE id=? AND account_id=? AND active=1",
                    (data.agent_id, account_id),
                ).fetchone()
            ):
                raise DomainError(404, "Owned agent not found")
            if c.execute(
                "SELECT 1 FROM source_connections WHERE account_id=? AND provider=? AND "
                "namespace=?",
                (account_id, data.provider, data.namespace),
            ).fetchone():
                raise DomainError(409, "This source namespace is already connected")
            c.execute(
                "INSERT INTO "
                "source_connections(id,account_id,agent_id,provider,namespace) VALUES "
                "(?,?,?,?,?)",
                (identifier, account_id, data.agent_id, data.provider, data.namespace),
            )
        return describe_source(
            {"id": identifier, **data.model_dump(), "active": True}, self.connectors
        )

    def sync_github(self, account_id, identifier, upstream):
        with self.database.connect() as c:
            connection = self.owned(c, account_id, identifier)
            if connection["provider"] != "github" or not connection["active"]:
                raise DomainError(409, "An active GitHub source is required")
        batch = upstream.sync(identifier, upstream.expected_cursor)
        return self.sync(account_id, identifier, batch, github=True)

    def sync(self, account_id, identifier, batch, *, github=False, sync_claim=None):
        digest = fingerprint(batch.model_dump())
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            connection = self.owned(c, account_id, identifier)
            if (
                connection["provider"] in ENABLED_CONNECTORS
                and connection["provider"] not in self.connectors
            ):
                raise DomainError(409, "Connector is disabled on this instance")
            if not connection["active"]:
                raise DomainError(409, "Source connection revoked")
            if c.execute(
                "SELECT 1 FROM connector_sync_settings WHERE connection_id=? AND enabled=0",
                (identifier,),
            ).fetchone():
                raise DomainError(409, "Sync is off for this connector")
            if sync_claim is not None:
                advanced = c.execute(
                    "UPDATE connector_sync_settings SET claim=NULL,retry_at=? "
                    "WHERE connection_id=? AND claim=? AND enabled=1",
                    (time.time(), identifier, sync_claim),
                )
                if not advanced.rowcount:
                    raise DomainError(409, "Connector sync was stopped or superseded")
            if (connection["provider"] == "github") != github:
                raise DomainError(400, "Use the registered source connector")
            previous = c.execute(
                "SELECT * FROM sync_runs WHERE connection_id=? AND client_key=?",
                (identifier, batch.client_key),
            ).fetchone()
            if previous:
                if previous["fingerprint"] != digest:
                    raise DomainError(409, "Import key reused with different data")
                return {"imported": previous["imported"], "duplicate": True}
            if connection["cursor"] != batch.expected_cursor:
                raise DomainError(409, "Source cursor changed; refresh before importing")
            for item in batch.records:
                identity = c.execute(
                    "SELECT id FROM external_identities WHERE connection_id=? AND external_id=?",
                    (identifier, item.external_id),
                ).fetchone()
                identity_id = identity["id"] if identity else str(uuid4())
                if not identity:
                    c.execute(
                        "INSERT INTO external_identities VALUES (?,?,?,?)",
                        (identity_id, identifier, item.external_id, str(uuid4())),
                    )
                claims = json.dumps(item.claims, sort_keys=True)
                relations = json.dumps(
                    [relation.model_dump() for relation in item.relations], sort_keys=True
                )
                old = c.execute(
                    "SELECT * FROM source_records WHERE connection_id=? AND source_id=?",
                    (identifier, item.source_id),
                ).fetchone()
                payload = json.dumps(item.model_dump(), sort_keys=True)
                if old:
                    history = c.execute(
                        "SELECT payload FROM source_record_history WHERE record_id=? AND version=?",
                        (old["id"], item.version),
                    ).fetchone()
                    if history and history["payload"] != payload:
                        raise DomainError(409, "Source version conflicts with import history")
                if old and old["external_identity_id"] != identity_id:
                    raise DomainError(
                        409, "Record identity conflict; explicit reconciliation required"
                    )
                if old and old["version"] == item.version:
                    if (
                        old["claims"],
                        old["relations"],
                        bool(old["deleted"]),
                        old["observed_at"],
                    ) != (claims, relations, item.deleted, item.observed_at):
                        raise DomainError(
                            409, "Source version conflicts with previously imported data"
                        )
                    continue
                if old and item.observed_at < old["observed_at"]:
                    raise DomainError(409, "An older observation cannot replace a newer record")
                c.execute(
                    "INSERT INTO source_records VALUES (?,?,?,?,?,?,?,?,?) ON "
                    "CONFLICT(connection_id,source_id) DO UPDATE SET "
                    "version=excluded.version,claims=excluded.claims,relations=excluded.r"
                    "elations,observed_at=excluded.observed_at,deleted=excluded.deleted",
                    (
                        str(uuid4()),
                        identifier,
                        item.source_id,
                        item.version,
                        identity_id,
                        claims,
                        relations,
                        item.observed_at,
                        item.deleted,
                    ),
                )
                record_id = c.execute(
                    "SELECT id FROM source_records WHERE connection_id=? AND source_id=?",
                    (identifier, item.source_id),
                ).fetchone()["id"]
                c.execute(
                    "INSERT OR IGNORE INTO source_record_history VALUES (?,?,?)",
                    (record_id, item.version, payload),
                )
            c.execute(
                "UPDATE source_connections SET cursor=?,generation=generation+1 WHERE id=?",
                (batch.next_cursor, identifier),
            )
            c.execute(
                "INSERT INTO sync_runs VALUES (?,?,?,?,?,?)",
                (
                    str(uuid4()),
                    identifier,
                    batch.client_key,
                    digest,
                    len(batch.records),
                    time.time(),
                ),
            )
        return {"imported": len(batch.records), "duplicate": False, "cursor": batch.next_cursor}

    def revoke(self, account_id, identifier):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self.owned(c, account_id, identifier)
            c.execute(
                "UPDATE source_connections SET active=0,generation=generation+1 WHERE id=?",
                (identifier,),
            )
            c.execute(
                "UPDATE connector_sync_settings SET enabled=0,queued=0,claim=NULL "
                "WHERE connection_id=?",
                (identifier,),
            )
            c.execute("UPDATE data_grants SET active=0 WHERE connection_id=?", (identifier,))
        return {"revoked": True}
