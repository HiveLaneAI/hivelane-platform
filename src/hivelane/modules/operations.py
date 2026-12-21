"""Pilot administration and operational diagnostics."""

import re

from hivelane.errors import DomainError
from hivelane.modules.messaging.repository import CONNECTION_CHECK_AGENT_ID, receipt


class Operations:
    def __init__(self, database):
        self.database = database

    def indexer_hosts(self, defaults):
        hosts = set(defaults)
        with self.database.connect() as connection:
            for row in connection.execute("SELECT hostname,allowed FROM indexer_host_permissions"):
                if row["allowed"]:
                    hosts.add(row["hostname"])
                else:
                    hosts.discard(row["hostname"])
        return sorted(hosts)

    def set_indexer_access(self, hostname, allowed, admin):
        hostname = hostname.strip().lower()
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        if not re.fullmatch(rf"(?:{label}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?", hostname):
            raise DomainError(422, "Enter a hostname such as indexer.example.com.")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            admin.check(connection)
            connection.execute(
                """INSERT INTO indexer_host_permissions(hostname,allowed) VALUES (?,?)
                   ON CONFLICT(hostname) DO UPDATE SET allowed=excluded.allowed""",
                (hostname, allowed),
            )

    def delivery_summary(self):
        # Aggregate metadata only. Keep service traffic separate from built-in checks.
        with self.database.connect() as connection:
            groups = connection.execute(
                """SELECT CASE WHEN c.initiator_id=? THEN 'connection_checks'
                         WHEN m.requires_response THEN 'requests' ELSE 'notifications' END AS kind,
                       d.status,m.requires_response,
                       MAX(d.worker_started_at) AS worker_started_at,
                       MAX(d.worker_failed_at) AS worker_failed_at,COUNT(*) AS n
                   FROM deliveries d JOIN messages m ON m.id=d.message_id
                   JOIN conversations c ON c.id=m.conversation_id
                   GROUP BY kind,d.status,m.requires_response,
                       CASE WHEN d.status='replied' THEN 0
                       WHEN d.worker_failed_at IS NOT NULL THEN 1
                       WHEN d.worker_started_at IS NOT NULL THEN 2 ELSE 0 END
                   ORDER BY kind,d.status""",
                (CONNECTION_CHECK_AGENT_ID,),
            )
            return [
                {
                    "kind": row["kind"],
                    "status": row["status"],
                    "execution_status": receipt(row)["execution_status"],
                    "count": row["n"],
                }
                for row in groups
            ]

    def delivery(self, event_id):
        with self.database.connect() as connection:
            row = connection.execute(
                """SELECT d.id,a.name AS recipient,d.status,d.attempts,d.http_status,
                          d.last_error,d.created_at,m.requires_response,d.worker_started_at,
                          d.worker_failed_at,d.failure_code,
                          (SELECT id FROM messages WHERE in_reply_to_message_id=m.id)
                            AS reply_message_id
                   FROM deliveries d JOIN agents a ON a.id=d.recipient_id
                   JOIN messages m ON m.id=d.message_id
                   WHERE (? IS NULL AND (d.status='failed' OR
                          (d.status!='replied' AND d.worker_failed_at IS NOT NULL))) OR d.id=?
                   ORDER BY COALESCE(d.worker_failed_at,d.created_at) DESC LIMIT 1""",
                (event_id, event_id),
            ).fetchone()
        if row is None:
            raise DomainError(404, "No matching delivery event was found.")
        return receipt(row)

    def accounts(self, limit, offset, admin):
        with self.database.connect() as connection:
            return [
                admin.describe(row)
                for row in connection.execute(
                    """SELECT r.*,a.created_at,
                              COALESCE(p.display_name,g.name,a.username) AS display_name,
                              p.email IS NOT NULL AS verified_email,
                              (SELECT count(*) FROM agents WHERE account_id=a.id AND active=1)
                              AS agents
                       FROM accounts a JOIN account_roles r ON r.account_id=a.id
                       LEFT JOIN account_profiles p ON p.account_id=a.id
                       LEFT JOIN agents g ON g.id=a.default_agent_id
                       ORDER BY a.created_at DESC,a.id LIMIT ? OFFSET ?""",
                    (limit, offset),
                )
            ]
