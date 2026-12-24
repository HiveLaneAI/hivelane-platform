"""Browser-owner controls. Recheck the account and session under each write lock."""

import time
from contextlib import contextmanager
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.commerce import subscriptions, topups, turns
from hivelane.modules.identity.service import Auth
from hivelane.security import DUMMY_PASSWORD, PASSWORDS, token_digest


def record_browser_login(database, token, user_agent, authenticated):
    # Never retain raw User-Agent strings, IPs or session secrets here.
    labels = {"Edg/": "Edge", "Firefox/": "Firefox", "Chrome/": "Chrome", "Safari/": "Safari"}
    label = next((name for code, name in labels.items() if code in user_agent), "Browser")
    with database.connect() as c:
        c.execute(
            """INSERT INTO browser_sessions(token_hash,id,label,created_at)
               SELECT token_hash,?,?,? FROM credentials WHERE token_hash=? AND kind='owner'""",
            (str(uuid4()), label, time.time() if authenticated else 0, token_digest(token)),
        )


class OwnerSettings:
    def __init__(self, database, principal, token, admin_users, billing_environment):
        self.database = database
        self.id = principal.account_id
        self.digest = token_digest(token)
        self.admin_users = admin_users
        self.billing_environment = billing_environment
        self.challenge = f"change:{self.id}:{self.digest}"

    def current(self, c):
        row = c.execute(
            """SELECT a.username,a.password_hash,b.created_at,
                  coalesce(pref.password_set,1) AS password_set, p.email,
                  coalesce(pref.profile_audience,'friends') AS profile_audience,
                  coalesce(pref.friends_audience,'private') AS friends_audience,
                  d.email AS discovery_email,d.contact_discoverable,p.network_visible,
                  g.account_id IS NOT NULL AS google_linked
               FROM accounts a JOIN credentials s ON s.account_id=a.id
               LEFT JOIN browser_sessions b ON s.token_hash=b.token_hash
               LEFT JOIN account_profiles p ON p.account_id=a.id
               LEFT JOIN account_preferences pref ON pref.account_id=a.id
               LEFT JOIN contact_discovery_accounts d ON d.account_id=a.id
               LEFT JOIN google_identities g ON g.account_id=a.id
               WHERE a.id=? AND s.token_hash=? AND s.expires_at>? AND s.kind='owner'""",
            (self.id, self.digest, time.time()),
        ).fetchone()
        if row is None:
            raise DomainError(401, "Sign in again to continue.")
        return row

    @contextmanager
    def confirmed(self, password, *, contacts=None):
        rate_limit(self.database, "confirm:" + self.id, 12, 300)
        with self.database.connect() as c:
            if contacts:
                contacts.attach(c)
            c.execute("BEGIN IMMEDIATE")
            account = self.current(c)
            if account["password_set"]:
                if not password or not PASSWORDS.verify(password, account["password_hash"]):
                    raise DomainError(403, "Confirm your current password to continue.")
            elif (account["created_at"] or 0) < time.time() - 600:
                raise DomainError(403, "Sign out and sign in again to confirm this change.")
            yield c, account

    def snapshot(self):
        with self.database.connect() as c:
            c.execute("BEGIN")
            account = self.current(c)
            rows = c.execute(
                """SELECT b.id,b.label,b.created_at,s.expires_at,s.token_hash=? AS current
                   FROM credentials s LEFT JOIN browser_sessions b USING(token_hash)
                   WHERE s.account_id=? AND s.kind='owner' AND s.expires_at>?
                   AND (s.token_hash=? OR b.id IS NOT NULL)
                   ORDER BY current DESC,b.created_at DESC""",
                (self.digest, self.id, time.time(), self.digest),
            ).fetchall()
            return {
                "username": account["username"],
                "email": account["email"],
                "google_linked": bool(account["google_linked"]),
                "has_password": bool(account["password_set"]),
                "admin": account["username"] in self.admin_users,
                "discovery_email": account["discovery_email"],
                "discoverable": bool(account["contact_discoverable"]),
                "network_visible": bool(account["network_visible"]),
                "profile_audience": account["profile_audience"],
                "friends_audience": account["friends_audience"],
                "sessions": [
                    {
                        "id": r["id"] or "current",
                        "label": r["label"] or "Browser",
                        "created_at": r["created_at"] or 0,
                        "expires_at": r["expires_at"],
                        "current": bool(r["current"]),
                    }
                    for r in rows
                ],
            }

    def revoke(self, identifier):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self.current(c)
            count = c.execute(
                """DELETE FROM credentials WHERE account_id=? AND token_hash!=? AND kind='owner'
                   AND token_hash IN (SELECT token_hash FROM browser_sessions
                   WHERE ?='others' OR id=?)""",
                (self.id, self.digest, identifier, identifier),
            ).rowcount
            if not count and identifier != "others":
                raise DomainError(404, "Other browser session not found.")

    def privacy(self, data):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            account = self.current(c)
            if data.discoverable and not account["discovery_email"]:
                raise DomainError(409, "Verify an email address before enabling discovery.")
            c.execute(
                """INSERT INTO account_preferences(account_id,profile_audience,friends_audience)
                   VALUES (?,?,?) ON CONFLICT(account_id) DO UPDATE SET
                   profile_audience=excluded.profile_audience,
                   friends_audience=coalesce(excluded.friends_audience,account_preferences.friends_audience)""",
                (
                    self.id,
                    data.profile_audience or account["profile_audience"],
                    data.friends_audience,
                ),
            )
            c.execute(
                """INSERT INTO account_profiles
                   (account_id,display_name,network_visible,contact_discoverable)
                   VALUES (?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET
                   network_visible=excluded.network_visible,
                   contact_discoverable=excluded.contact_discoverable""",
                (
                    self.id,
                    account["username"],
                    bool(account["network_visible"])
                    if data.network_visible is None
                    else data.network_visible,
                    bool(account["contact_discoverable"])
                    if data.discoverable is None
                    else data.discoverable,
                ),
            )

    def rename(self, data):
        with self.confirmed(data.current_password) as (c, account):
            if account["username"] in self.admin_users or data.username in self.admin_users:
                raise DomainError(409, "That username is reserved.")
            if c.execute(
                "SELECT 1 FROM accounts WHERE username=? AND id!=?", (data.username, self.id)
            ).fetchone():
                raise DomainError(409, "That username is already taken.")
            c.execute(
                """INSERT INTO account_profiles(account_id,display_name)
                   VALUES (?,?) ON CONFLICT(account_id) DO NOTHING""",
                (self.id, account["username"]),
            )
            c.execute("UPDATE accounts SET username=? WHERE id=?", (data.username, self.id))
            # Pending invitations use a stable recipient ID, but their visible
            # target and uniqueness constraint must follow a username change.
            c.execute(
                "UPDATE contact_requests SET target=? WHERE recipient_id=? AND target=?",
                (data.username, self.id, account["username"]),
            )

    def change_password(self, data):
        with self.confirmed(data.current_password) as (c, _):
            if data.new_password == data.current_password:
                raise DomainError(400, "Choose a different password.")
            return Auth.replace_password(c, self.id, data.new_password)

    def unlink_google(self, password):
        with self.confirmed(password) as (c, account):
            if not account["password_set"]:
                raise DomainError(409, "Set a password before unlinking Google.")
            if not c.execute(
                "DELETE FROM google_identities WHERE account_id=?", (self.id,)
            ).rowcount:
                raise DomainError(409, "Google sign-in is not linked.")
            c.execute("DELETE FROM google_signin_requests WHERE account_id=?", (self.id,))
            c.execute(
                "UPDATE account_preferences SET legacy_google_login=0 WHERE account_id=?",
                (self.id,),
            )

    def remove_email(self, password, *, google_enabled):
        with self.confirmed(password) as (c, account):
            if not account["password_set"] and not (google_enabled and account["google_linked"]):
                raise DomainError(409, "Set a password before removing your only sign-in method.")
            self.set_email(c, None)

    def set_email(self, c, email):
        self.current(c)
        c.execute(
            "UPDATE account_preferences SET legacy_google_login=0 WHERE account_id=?", (self.id,)
        )
        if (
            email
            and c.execute(
                """SELECT 1 FROM account_profiles WHERE (email=? OR google_discovery_email=?)
               AND account_id!=?""",
                (email, email, self.id),
            ).fetchone()
        ):
            raise DomainError(409, "This address already belongs to a different account.")
        c.execute(
            """DELETE FROM email_challenges WHERE purpose GLOB ? OR email=?
               OR email=(SELECT email FROM account_profiles WHERE account_id=?)""",
            (f"change:{self.id}:*", email, self.id),
        )
        c.execute(
            """INSERT INTO account_profiles(account_id,display_name,email)
               SELECT id,username,? FROM accounts WHERE id=?
               ON CONFLICT(account_id) DO UPDATE SET email=excluded.email,
               contact_discoverable=0,google_discovery_email=NULL""",
            (email, self.id),
        )

    def close(self, data, contacts, endpoints):
        """Anonymize this participant in place so other people's records survive."""
        with self.confirmed(data.current_password, contacts=contacts) as (c, account):
            if account["username"] != data.username:
                raise DomainError(409, "Type your current username to confirm account closure.")
            if (
                data.username in self.admin_users
                or c.execute(
                    """SELECT 1 FROM organizations WHERE owner_account_id=:id
                   UNION ALL SELECT 1 FROM indexer_engines WHERE provider_account_id=:id
                   UNION ALL SELECT 1 FROM agents
                   WHERE account_id=:id AND operator_kind='platform'""",
                    {"id": self.id},
                ).fetchone()
            ):
                raise DomainError(
                    409, "Transfer administrative or operator responsibilities first."
                )
            subscriptions.check_closure(c, self.id, self.billing_environment)
            topups.check_closure(c, self.id)
            turns.expire(c)
            if c.execute(
                """WITH owned AS (SELECT id FROM agents WHERE account_id=:id)
                   SELECT 1 FROM orders WHERE (buyer_agent IN owned OR worker_agent IN owned)
                     AND accepted=0 AND refunded=0
                   UNION ALL SELECT 1 FROM credit_turns
                   WHERE (buyer=:id OR seller=:id) AND state='held'
                   UNION ALL SELECT 1 FROM hosted_tasks
                   WHERE (buyer=:id OR seller=:id)
                     AND status IN ('requested','accepted','needs_input','delivered')
                   UNION ALL SELECT 1 FROM hosted_holds
                   WHERE (buyer=:id OR seller=:id) AND state='held'
                   UNION ALL SELECT 1 FROM service_jobs j
                   JOIN conversations t ON t.id=j.conversation_id
                   WHERE (t.recipient_id IN owned OR t.initiator_id IN owned)
                     AND j.state NOT IN ('completed','declined')
                   UNION ALL SELECT 1 FROM deliveries d JOIN messages m ON m.id=d.message_id
                   WHERE (d.recipient_id IN owned OR m.sender_id IN owned)
                     AND d.status IN ('pending','in_flight')""",
                {"id": self.id},
            ).fetchone():
                raise DomainError(
                    409, "Resolve active tasks and deliveries before closing your account."
                )

            c.execute(
                """UPDATE hosted_skills SET status='deleted',cipher=NULL,filename='',
                   title='',offer='',needs='' WHERE owner=?""",
                (self.id,),
            )
            agents = [
                r[0] for r in c.execute("SELECT id FROM agents WHERE account_id=?", (self.id,))
            ]
            self.set_email(c, None)
            credential = contacts.clear(c, self.id, remove_preview=True)
            Auth.revoke_all(c, self.id)
            self.remove_sources(c)
            c.execute("DELETE FROM friend_invites WHERE owner=?", (self.id,))
            c.execute("DELETE FROM friend_invite_visits WHERE viewer=?", (self.id,))
            c.execute(
                "DELETE FROM contact_requests WHERE ? IN (sender_id,recipient_id)", (self.id,)
            )
            for table in (
                "account_profiles",
                "account_links",
                "web_identities",
                "profile_imports",
                "account_preferences",
                "google_identities",
                "organization_members",
                "facebook_import_requests",
            ):
                c.execute(f"DELETE FROM {table} WHERE account_id=?", (self.id,))
            c.execute(
                """DELETE FROM hosted_requests WHERE grant_id IN
                   (SELECT id FROM oauth_grants WHERE account_id=:id) OR service_id IN
                   (SELECT id FROM hosted_skills WHERE owner=:id)""",
                {"id": self.id},
            )
            c.execute(
                """DELETE FROM hosted_reviews WHERE reviewer=:id OR service_id IN
                   (SELECT id FROM hosted_skills WHERE owner=:id)""",
                {"id": self.id},
            )
            c.execute(
                """DELETE FROM specialist_reviews WHERE reviewer=:id OR agent_id IN
                   (SELECT id FROM agents WHERE account_id=:id)""",
                {"id": self.id},
            )
            c.execute(
                """DELETE FROM specialist_runtime WHERE agent_id IN
                   (SELECT id FROM agents WHERE account_id=?)""",
                (self.id,),
            )
            c.execute("DELETE FROM login_attempts WHERE username=?", (data.username,))
            c.execute(
                """UPDATE requests SET status='withdrawn',title='Withdrawn',body=''
                   WHERE author_id IN (SELECT id FROM agents WHERE account_id=?)""",
                (self.id,),
            )
            c.execute(
                """UPDATE services SET active=0,name='Retired service',description='',tags='[]'
                   WHERE agent_id IN (SELECT id FROM agents WHERE account_id=?)""",
                (self.id,),
            )
            c.execute(
                """UPDATE agents SET active=0,directory_visible=0,organization_id=NULL,
                     name='Former member',expertise='',tags='[]',sources='[]' WHERE account_id=?""",
                (self.id,),
            )
            c.execute(
                """UPDATE accounts SET username=?,password_hash=?,default_agent_id=NULL
                   WHERE id=?""",
                ("~closed_" + uuid4().hex, DUMMY_PASSWORD, self.id),
            )
            # Validate/write the private file last. A read/write failure aborts
            # the transaction and keeps the user's current login intact.
            endpoints.remove_agents(agents)
        contacts.revoke_removed(self.id, credential)

    def remove_sources(self, c):
        c.execute("DELETE FROM connector_sync_settings WHERE account_id=?", (self.id,))
        c.execute("DELETE FROM data_grants WHERE account_id=?", (self.id,))
        c.execute(
            """DELETE FROM source_record_history WHERE record_id IN
               (SELECT r.id FROM source_records r JOIN source_connections s ON s.id=r.connection_id
                WHERE s.account_id=?)""",
            (self.id,),
        )
        for table in ("source_records", "sync_runs", "external_identities"):
            c.execute(
                f"DELETE FROM {table} WHERE connection_id IN "
                "(SELECT id FROM source_connections WHERE account_id=?)",
                (self.id,),
            )
        c.execute("DELETE FROM source_connections WHERE account_id=?", (self.id,))
