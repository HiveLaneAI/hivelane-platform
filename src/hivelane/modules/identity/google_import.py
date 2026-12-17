"""Private Google profile imports and contact discovery."""

import json
import secrets
import time

from hivelane.connectors.google_contacts import INACTIVITY, GoogleContactSync
from hivelane.errors import DomainError
from hivelane.modules.identity.community import Community
from hivelane.security import token_digest

STATE_LIFETIME = 600


class GoogleImport:
    def __init__(self, database, provider):
        self.database = database
        self.provider = provider
        self.sync = GoogleContactSync(database, provider)

    @staticmethod
    def contact_source(email):
        return {"provider": "google", "label": "Google Contacts", "email": email}

    def snapshot(self, account_id, *, include_connected=True, preview=False):
        enabled = self.provider.enabled
        with self.database.connect() as connection:
            self.sync.attach(connection)
            connection.execute("BEGIN")
            profile = connection.execute(
                "SELECT contact_discoverable,google_discovery_email "
                "FROM contact_discovery_accounts WHERE account_id=?",
                (account_id,),
            ).fetchone()
            row = connection.execute(
                "SELECT payload,imported_at FROM profile_imports "
                "WHERE account_id=? AND provider='google'",
                (account_id,),
            ).fetchone()
            cache = connection.execute(
                "SELECT fingerprints,synced_at,queued,paused,credential IS NOT NULL AS active "
                "FROM contacts_cache.imports WHERE account_id=? AND last_visit>?",
                (account_id, time.time() - INACTIVITY),
            ).fetchone()
            imported = None
            if row:
                data = json.loads(row["payload"])
                fingerprints = set(json.loads(cache["fingerprints"])) if cache else set()
                members = []
                if enabled and fingerprints:
                    candidates = connection.execute(
                        """SELECT a.username,a.id,p.display_name,p.email,ap.photo_url,
                                  coalesce(pref.profile_audience,'friends') AS audience,
                                  CASE WHEN ap.member_profile_saved THEN ap.bio ELSE '' END AS bio
                           FROM contact_discovery_accounts p
                           JOIN accounts a ON a.id=p.account_id
                           JOIN account_profiles ap ON ap.account_id=p.account_id
                           LEFT JOIN account_preferences pref ON pref.account_id=a.id
                           WHERE p.contact_discoverable=1
                           AND p.account_id!=? AND (? OR NOT EXISTS (
                               SELECT 1 FROM contact_requests r WHERE
                               (r.sender_id=? AND r.recipient_id=p.account_id) OR
                               (r.recipient_id=? AND r.sender_id=p.account_id)
                           )) ORDER BY p.display_name,a.username""",
                        (account_id, include_connected, account_id, account_id),
                    )
                    for candidate in candidates:
                        email = candidate["email"]
                        if self.sync.fingerprint(account_id, email) not in fingerprints:
                            continue
                        member = {k: candidate[k] for k in ("username", "display_name")}
                        if candidate["photo_url"]:
                            member["photo_url"] = candidate["photo_url"]
                        if preview:
                            member.update(
                                bio=candidate["bio"]
                                if Community.allowed(
                                    connection, account_id, candidate["id"], candidate["audience"]
                                )
                                else "",
                                sources=[self.contact_source(email)],
                            )
                        members.append(member)
                imported = {
                    "display_name": data["display_name"],
                    "bio": data["bio"],
                    "photo_url": data.get("photo_url"),
                    "contacts_included": bool(cache),
                    "has_more_contacts": data["has_more_contacts"],
                    "needs_contact_reimport": (data["contacts_included"] and not cache),
                    "imported_at": cache["synced_at"] if cache else row["imported_at"],
                    "members": members,
                }
        return {
            "enabled": enabled,
            "sync_active": bool(cache and cache["active"] and not cache["paused"]),
            "sync_paused": bool(cache and cache["paused"]),
            "sync_pending": bool(cache and cache["queued"]),
            "has_verified_email": profile is not None,
            "google_discovery_email": profile["google_discovery_email"] if profile else None,
            "discoverable": profile is not None and bool(profile["contact_discoverable"]),
            "imported": imported,
        }

    def matched_source(self, connection, viewer, member):
        if viewer == member or not self.provider.enabled:
            return None
        self.sync.attach(connection)
        row = connection.execute(
            """SELECT d.email, i.fingerprints FROM contact_discovery_accounts d
               JOIN contacts_cache.imports i ON i.account_id=? AND i.last_visit>?
               WHERE d.account_id=? AND d.contact_discoverable=1""",
            (viewer, time.time() - INACTIVITY, member),
        ).fetchone()
        if row and self.sync.fingerprint(viewer, row["email"]) in json.loads(row["fingerprints"]):
            return self.contact_source(row["email"])
        return None

    def set_discoverable(self, account_id, discoverable):
        with self.database.connect() as connection:
            updated = connection.execute(
                "UPDATE account_profiles SET contact_discoverable=? WHERE account_id=? "
                "AND (NOT ? OR account_id IN (SELECT account_id FROM contact_discovery_accounts))",
                (discoverable, account_id, discoverable),
            )
            if discoverable and not updated.rowcount:
                raise DomainError(
                    409, "Import Google Contacts with a verified Gmail address first."
                )

    def start(self, account_id, include_contacts):
        if not self.provider.enabled:
            raise DomainError(503, "Google profile import is unavailable on this server.")
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        with self.database.connect() as connection:
            self.reserve(connection, account_id, state, verifier, include_contacts)
        return {"authorization_url": self.provider.authorize(state, verifier, include_contacts)}

    @staticmethod
    def reserve(connection, account_id, state, verifier, include_contacts):
        now = time.time()
        connection.execute("DELETE FROM google_import_requests WHERE expires_at<=?", (now,))
        connection.execute(
            """INSERT INTO google_import_requests
               (account_id,state_hash,verifier,include_contacts,expires_at) VALUES (?,?,?,?,?)
               ON CONFLICT(account_id) DO UPDATE SET state_hash=excluded.state_hash,
               verifier=excluded.verifier,include_contacts=excluded.include_contacts,
               expires_at=excluded.expires_at,consumed=0""",
            (account_id, token_digest(state), verifier, include_contacts, now + STATE_LIFETIME),
        )

    def complete(self, account_id, state, code):
        if not self.provider.enabled:
            raise DomainError(503, "Google profile import is unavailable on this server.")
        key = (account_id, token_digest(state))
        with self.database.connect() as connection:
            request = connection.execute(
                """UPDATE google_import_requests SET consumed=1
                   WHERE account_id=? AND state_hash=? AND expires_at>? AND consumed=0
                   RETURNING verifier,include_contacts""",
                (*key, time.time()),
            ).fetchone()
        if request is None:
            raise DomainError(400, "This import link has expired. Start a new import.")
        data = self.provider.fetch(code, request["verifier"], request["include_contacts"])
        self.save(account_id, state, data)

    def save(self, account_id, state, data):
        verified_gmail = data.pop("verified_gmail")
        emails = data.pop("contact_emails")
        refresh = data.pop("refresh_token", None)
        now = time.time()
        with self.database.connect() as connection:
            self.sync.attach(connection)
            deleted = connection.execute(
                "DELETE FROM google_import_requests WHERE account_id=? AND state_hash=? "
                "AND expires_at>?",
                (account_id, token_digest(state), now),
            )
            if not deleted.rowcount:
                raise DomainError(409, "This Google import was canceled or replaced.")
            connection.execute(
                "UPDATE account_preferences SET legacy_google_login=0 WHERE account_id=?",
                (account_id,),
            )
            if data["contacts_included"]:
                self.sync.save(connection, account_id, emails, refresh, now)
                self.replace_discovery_email(connection, account_id, verified_gmail)
            else:
                previous = connection.execute(
                    "SELECT payload FROM profile_imports WHERE account_id=? AND provider='google'",
                    (account_id,),
                ).fetchone()
                if previous:
                    saved = json.loads(previous["payload"])
                    for field in ("contacts_included", "has_more_contacts"):
                        data[field] = saved.get(field, False)
            connection.execute(
                """INSERT INTO profile_imports (account_id,provider,payload,imported_at)
                   VALUES (?,'google',?,?) ON CONFLICT(account_id,provider) DO UPDATE SET
                   payload=excluded.payload,imported_at=excluded.imported_at""",
                (account_id, json.dumps(data), now),
            )

    @staticmethod
    def replace_discovery_email(connection, account_id, email):
        profile = connection.execute(
            "SELECT email FROM account_profiles WHERE account_id=?", (account_id,)
        ).fetchone()
        if profile and profile["email"] is not None:
            return
        if email is None:
            connection.execute(
                "UPDATE account_profiles SET google_discovery_email=NULL,contact_discoverable=0 "
                "WHERE account_id=? AND google_discovery_email IS NOT NULL",
                (account_id,),
            )
            return
        in_use = connection.execute(
            "SELECT 1 FROM account_profiles WHERE (email=? OR google_discovery_email=?) "
            "AND account_id!=?",
            (email, email, account_id),
        ).fetchone()
        if in_use:
            raise DomainError(
                409, "That Gmail address is already linked to another Hivelane account."
            )
        connection.execute(
            """INSERT INTO account_profiles(account_id,display_name,google_discovery_email)
               SELECT id,username,? FROM accounts WHERE id=?
               ON CONFLICT(account_id) DO UPDATE SET
               contact_discoverable=CASE
                   WHEN google_discovery_email=excluded.google_discovery_email
                   THEN contact_discoverable ELSE 0 END,
               google_discovery_email=excluded.google_discovery_email""",
            (email, account_id),
        )

    def remove(self, account_id, *, contacts_only=False):
        with self.database.connect() as connection:
            self.sync.attach(connection)
            connection.execute("BEGIN IMMEDIATE")
            credential = self.sync.clear(connection, account_id, remove_preview=not contacts_only)
        self.sync.revoke_removed(account_id, credential)
