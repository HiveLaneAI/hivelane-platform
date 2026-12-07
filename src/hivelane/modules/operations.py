"""Pilot administration and operational diagnostics."""

import re

from hivelane.errors import DomainError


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

    def set_indexer_access(self, hostname, allowed):
        hostname = hostname.strip().lower()
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        if not re.fullmatch(rf"(?:{label}\.)+[a-z](?:[a-z0-9-]{{0,61}}[a-z0-9])?", hostname):
            raise DomainError(422, "Enter a hostname such as indexer.example.com.")
        with self.database.connect() as connection:
            connection.execute(
                """INSERT INTO indexer_host_permissions(hostname,allowed) VALUES (?,?)
                   ON CONFLICT(hostname) DO UPDATE SET allowed=excluded.allowed""",
                (hostname, allowed),
            )

    def delivery(self, event_id):
        with self.database.connect() as connection:
            row = connection.execute(
                """SELECT d.id,a.name AS recipient,d.status,d.attempts,d.http_status,
                          d.last_error,d.created_at
                   FROM deliveries d JOIN agents a ON a.id=d.recipient_id
                   WHERE (? IS NULL AND d.status='failed') OR d.id=?
                   ORDER BY d.created_at DESC LIMIT 1""",
                (event_id, event_id),
            ).fetchone()
        if row is None:
            raise DomainError(404, "No matching delivery event was found.")
        return dict(row)

    def accounts(self, limit, offset):
        with self.database.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    """SELECT a.username,a.created_at,a.must_change_password,
                              COALESCE(p.display_name,g.name,a.username) AS display_name,
                              p.email IS NOT NULL AS verified_email,
                              (SELECT count(*) FROM agents WHERE account_id=a.id AND active=1)
                              AS agents
                       FROM accounts a LEFT JOIN account_profiles p ON p.account_id=a.id
                       LEFT JOIN agents g ON g.id=a.default_agent_id
                       WHERE a.username NOT LIKE '!%'
                       ORDER BY a.created_at DESC,a.id LIMIT ? OFFSET ?""",
                    (limit, offset),
                )
            ]
