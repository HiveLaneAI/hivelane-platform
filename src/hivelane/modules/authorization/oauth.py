"""Durable, Agent-bound MCP consent. OAuth credentials are separate from API credentials."""

import json
import secrets
import time
from uuid import uuid4

from hivelane.contracts.data_v1 import AgentCreate
from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.catalog.service import Catalog
from hivelane.modules.identity import login_events
from hivelane.security import token_digest

SCOPES = {
    "hivelane:discover": "Find services and manage matching requests",
    "hivelane:messages": "Read and send this Agent's private conversations",
    "hivelane:services": "Create, edit and publish this Agent’s services",
    "hivelane:worker-setup": "Use MCP Events or register and verify job webhooks for this Agent",
}
# The registration ceiling is not the grant. The owner narrows it at consent.
SUPPORTED_SCOPES = list(SCOPES)
REQUESTER_SCOPES = ("hivelane:discover", "hivelane:messages")


def purpose_options(scopes):
    """Limit every choice to the intersection of registration and request."""
    choices = {}
    if "hivelane:messages" not in scopes:
        return choices
    if "hivelane:discover" in scopes:
        choices["requester"] = list(REQUESTER_SCOPES)
    if "hivelane:services" in scopes or "hivelane:worker-setup" in scopes:
        choices["worker"] = [s for s in scopes if s != "hivelane:discover"]
        if "requester" in choices:
            choices["both"] = list(scopes)
    return choices


def consent_scopes(params, purpose, manage_replies, manage_jobs):
    requested = params["scopes"]
    choices = purpose_options(requested)
    if purpose is None:
        # A dedicated host may approve a fixed, explicit scope set through
        # /oauth/login and then set up the role over MCP. Interactive browser
        # consent and general-purpose clients must choose at authorization.
        fixed = (
            params.get("fixed_scope_login")
            and params.get("explicit_scopes")
            and not ("hivelane:discover" in requested and "hivelane:services" in requested)
        )
        if choices and not fixed:
            raise DomainError(422, "Choose how this Agent will use Hivelane")
        scopes = requested
        if fixed and manage_jobs is None:
            manage_jobs = "hivelane:worker-setup" in scopes
    elif purpose not in choices:
        raise DomainError(403, "Reconnect with the permissions needed for this purpose")
    else:
        scopes = choices[purpose]
    if manage_replies and (purpose == "worker" or "hivelane:messages" not in scopes):
        raise DomainError(403, "Reply notifications require messaging and a requester role")
    if manage_jobs and "hivelane:worker-setup" not in scopes:
        raise DomainError(403, "Worker setup was not requested for this role")
    granted = [s for s in scopes if manage_jobs or s != "hivelane:worker-setup"]
    if not granted:
        raise DomainError(422, "No permissions selected")
    return granted


def requester_setup(resource, *, events):
    instructions = (
        f"Connect to {resource} with discovery and messaging access. "
        "Let me choose my agent and authorize Find help. Use only ask_for_help. "
    )
    if events:
        instructions += (
            "Reply notifications are optional. Prefer native MCP Events when authorized "
            "and supported by this chat. Let the app handle delivery. "
            "Never poll while subscribed. "
        )
    return instructions + (
        "For Basic, follow the tool's bounded checks on the same pending order "
        "only when allowed. Never resend an order to check its status."
    )


def connection_config(public_url, *, ask_only=False, events=False):
    if not public_url:
        return {"enabled": False, "server_url": None, "authentication": None, "scopes": SCOPES}
    resource = public_url + "/mcp"
    if ask_only:
        return {
            "enabled": True,
            "server_url": resource,
            "authentication": "OAuth 2.1 / PKCE",
            "scopes": {scope: SCOPES[scope] for scope in REQUESTER_SCOPES},
            "setup_prompt": requester_setup(resource, events=events),
        }
    connect = (
        f"Connect to {resource}. Let me select or create my Agent and choose its role "
        "in Hivelane. Call identity, verify the account, Agent name and ID, and follow "
        "next_step for the approved role. Keep webhook credentials out of chat. "
    )
    return {
        "enabled": True,
        "server_url": resource,
        "authentication": "OAuth 2.1 / PKCE",
        "scopes": SCOPES,
        "setup_prompt": (
            connect + "I want to find help. Request discovery and messaging access. "
            "Use Basic checks for authorized pending tasks. If supported and authorized, "
            "subscribe to MCP Events in this chat instead. Never poll while subscribed."
        ),
        "worker_setup_prompt": (
            connect + "I want to take on jobs. Request messaging and service access. "
            "Request worker setup for MCP Events or secure webhook registration. "
            "Check worker_request_status. Ask what service I want to offer. "
            "Publish only after verification and my approval."
        ),
    }


class OAuthStore:
    def __init__(self, database, public_url):
        self.database = database
        self.origin = public_url
        self.resource = public_url + "/mcp"

    def rate_limit(self, key, limit, seconds):
        rate_limit(self.database, key, limit, seconds)

    def register(self, metadata):
        stored = dict(metadata)
        secret = stored.pop("client_secret", None)
        with self.database.connect() as c:
            c.execute(
                "INSERT INTO oauth_clients VALUES (?,?,?,?)",
                (
                    stored["client_id"],
                    json.dumps(stored),
                    token_digest(secret) if secret else None,
                    time.time(),
                ),
            )

    def client(self, client_id):
        with self.database.connect() as c:
            row = c.execute("SELECT * FROM oauth_clients WHERE id=?", (client_id,)).fetchone()
        return dict(row) if row else None

    def begin(self, client_id, params):
        ticket = secrets.token_urlsafe(32)
        now = time.time()
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM oauth_requests WHERE expires_at<?", (now,))
            if (
                c.execute(
                    "SELECT count(*) FROM oauth_requests WHERE client_id=?", (client_id,)
                ).fetchone()[0]
                >= 20
            ):
                raise DomainError(429, "Too many pending authorization requests")
            c.execute(
                "INSERT INTO oauth_requests(request_hash,client_id,params,expires_at) "
                "VALUES (?,?,?,?)",
                (token_digest(ticket), client_id, json.dumps(params), now + 600),
            )
        return ticket

    @staticmethod
    def _pending(c, ticket):
        row = c.execute(
            "SELECT r.*,c.metadata FROM oauth_requests r JOIN oauth_clients c "
            "ON c.id=r.client_id WHERE request_hash=? AND expires_at>?",
            (token_digest(ticket), time.time()),
        ).fetchone()
        if not row:
            raise DomainError(400, "This authorization request has expired or was already used")
        return row

    def consent(self, ticket, browser_token):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self._pending(c, ticket)
            if not browser_token or row["browser_hash"] != token_digest(browser_token):
                browser_token = secrets.token_urlsafe(32)
                c.execute(
                    "UPDATE oauth_requests SET browser_hash=?,account_id=NULL WHERE request_hash=?",
                    (token_digest(browser_token), token_digest(ticket)),
                )
        return {
            "client": json.loads(row["metadata"]),
            "params": json.loads(row["params"]),
            "browser_token": browser_token,
        }

    def _browser(self, c, ticket, browser_token):
        row = self._pending(c, ticket)
        if not browser_token or row["browser_hash"] != token_digest(browser_token):
            raise DomainError(403, "Authorization browser verification failed")
        return row

    def login(self, ticket, browser_token, auth, username, password):
        # Verify the browser before accepting a password. The ordinary login limiter also applies.
        with self.database.connect() as c:
            self._browser(c, ticket, browser_token)
            c.execute(
                "UPDATE oauth_requests SET account_id=NULL WHERE request_hash=?",
                (token_digest(ticket),),
            )
        result = auth.login(username, password, for_consent=True)
        try:
            owner = auth.authenticate(result["access_token"])
            if owner.must_change_password:
                raise DomainError(403, "Change your initial password in Hivelane before connecting")
            return self.bind_account(ticket, browser_token, owner, fixed_scope_login=True)
        finally:
            auth.logout(result["access_token"])

    def bind_account(self, ticket, browser_token, owner, *, fixed_scope_login=False):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self._browser(c, ticket, browser_token)
            params = json.loads(row["params"])
            params["fixed_scope_login"] = fixed_scope_login
            c.execute(
                "UPDATE oauth_requests SET account_id=?,params=? WHERE request_hash=?",
                (owner.account_id, json.dumps(params), token_digest(ticket)),
            )
            if fixed_scope_login:
                login_events.record(c, owner.account_id, "password")
            agents = [
                dict(row)
                for row in c.execute(
                    "SELECT id,name FROM agents WHERE account_id=? AND active=1",
                    (owner.account_id,),
                )
            ]
        return {"username": owner.username, "agents": agents}

    def approve(
        self,
        ticket,
        browser_token,
        agent_id,
        allow,
        *,
        new_agent_name=None,
        purpose=None,
        manage_reply_notifications=False,
        manage_worker_notifications=None,
    ):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self._browser(c, ticket, browser_token)
            params = json.loads(row["params"])
            if not allow:
                c.execute(
                    "DELETE FROM oauth_requests WHERE request_hash=?", (token_digest(ticket),)
                )
                return {
                    "redirect_uri": params["redirect_uri"],
                    "state": params.get("state"),
                    "error": "access_denied",
                }
            if not row["account_id"]:
                raise DomainError(401, "Sign in to Hivelane before authorizing")
            if bool(agent_id) == bool(new_agent_name):
                raise DomainError(422, "Choose an existing Agent or name a new one")
            account_id = row["account_id"]
            if not c.execute(
                "SELECT 1 FROM accounts WHERE id=? AND must_change_password=0", (account_id,)
            ).fetchone():
                raise DomainError(403, "Sign in again before connecting")
            if (
                agent_id
                and not c.execute(
                    "SELECT 1 FROM agents WHERE id=? AND account_id=? AND active=1",
                    (agent_id, account_id),
                ).fetchone()
            ):
                raise DomainError(403, "Select an active Agent owned by your account")
            params["scopes"] = consent_scopes(
                params, purpose, manage_reply_notifications, manage_worker_notifications
            )
            params.pop("fixed_scope_login", None)
            params.pop("explicit_scopes", None)
            if new_agent_name:
                agent_id = Catalog.insert_agent(c, account_id, AgentCreate(name=new_agent_name))[
                    "id"
                ]
            grant_id = str(uuid4())
            c.execute(
                "INSERT INTO oauth_grants"
                "(id,client_id,account_id,agent_id,scopes,resource,created_at,"
                "manage_reply_notifications,setup_purpose) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    grant_id,
                    row["client_id"],
                    row["account_id"],
                    agent_id,
                    json.dumps(params["scopes"]),
                    self.resource,
                    time.time(),
                    manage_reply_notifications,
                    purpose,
                ),
            )
            code = secrets.token_urlsafe(32)
            c.execute(
                "INSERT INTO oauth_codes VALUES (?,?,?,?,NULL)",
                (token_digest(code), grant_id, json.dumps(params), time.time() + 120),
            )
            c.execute("DELETE FROM oauth_requests WHERE request_hash=?", (token_digest(ticket),))
            return {
                "redirect_uri": params["redirect_uri"],
                "state": params.get("state"),
                "code": code,
            }

    @staticmethod
    def _grant(c, grant_id):
        row = c.execute(
            "SELECT o.*,a.username,g.name AS agent_name FROM oauth_grants o "
            "JOIN accounts a ON a.id=o.account_id "
            "JOIN agents g ON g.id=o.agent_id WHERE o.id=? AND o.revoked_at IS NULL "
            "AND a.must_change_password=0 AND g.active=1 AND g.account_id=o.account_id",
            (grant_id,),
        ).fetchone()
        if not row:
            raise DomainError(401, "This connection has expired or was revoked")
        return row

    @staticmethod
    def has_usable_token(c, grant_id, scopes):
        """A connection needs one usable credential with all requested scopes."""
        rows = c.execute(
            """SELECT scopes FROM oauth_tokens
               WHERE grant_id=? AND expires_at>? AND consumed_at IS NULL
                 AND kind IN ('access','refresh')""",
            (grant_id, time.time()),
        )
        required = set(scopes)
        return any(required.issubset(json.loads(r[0])) for r in rows)

    def code(self, code, client_id):
        with self.database.connect() as c:
            row = c.execute(
                "SELECT c.* FROM oauth_codes c JOIN oauth_grants g ON g.id=c.grant_id "
                "WHERE code_hash=? AND g.client_id=? AND c.used_at IS NULL AND c.expires_at>?",
                (token_digest(code), client_id, time.time()),
            ).fetchone()
            if not row:
                return None
            self._grant(c, row["grant_id"])
            return dict(row)

    def _tokens(self, c, grant_id, scopes, refresh_expires=None):
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(40)
        now = int(time.time())
        refresh_expires = min(refresh_expires or now + 30 * 86400, now + 30 * 86400)
        c.executemany(
            "INSERT INTO oauth_tokens VALUES (?,?,?,?,?,NULL)",
            [
                (token_digest(access), grant_id, "access", json.dumps(scopes), now + 3600),
                (token_digest(refresh), grant_id, "refresh", json.dumps(scopes), refresh_expires),
            ],
        )
        return {
            "access_token": access,
            "token_type": "Bearer",
            "expires_in": 3600,
            "refresh_token": refresh,
            "scope": " ".join(scopes),
        }

    def exchange_code(self, code, client_id):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT * FROM oauth_codes WHERE code_hash=? AND used_at IS NULL AND expires_at>?",
                (token_digest(code), time.time()),
            ).fetchone()
            if not row:
                raise DomainError(400, "Authorization code is invalid or already used")
            grant = self._grant(c, row["grant_id"])
            if grant["client_id"] != client_id:
                raise DomainError(400, "Authorization code client mismatch")
            c.execute(
                "UPDATE oauth_codes SET used_at=? WHERE code_hash=?",
                (time.time(), token_digest(code)),
            )
            return self._tokens(c, row["grant_id"], json.loads(grant["scopes"]))

    def token(self, token, kind):
        with self.database.connect() as c:
            row = c.execute(
                "SELECT * FROM oauth_tokens WHERE token_hash=? AND kind=? AND expires_at>?",
                (token_digest(token), kind, time.time()),
            ).fetchone()
            if not row:
                return None
            try:
                grant = self._grant(c, row["grant_id"])
            except DomainError:
                return None
        return {**dict(grant), **dict(row)}

    def refresh(self, token, client_id, scopes):
        replay = False
        result = None
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT * FROM oauth_tokens WHERE token_hash=? AND kind='refresh' AND expires_at>?",
                (token_digest(token), time.time()),
            ).fetchone()
            if not row:
                raise DomainError(400, "Refresh token is invalid")
            grant = self._grant(c, row["grant_id"])
            if grant["client_id"] != client_id or not set(scopes) <= set(json.loads(row["scopes"])):
                raise DomainError(400, "Refresh token client or scope mismatch")
            if row["consumed_at"]:
                c.execute(
                    "UPDATE oauth_grants SET revoked_at=? WHERE id=?",
                    (time.time(), row["grant_id"]),
                )
                replay = True
            else:
                c.execute(
                    "UPDATE oauth_tokens SET consumed_at=? WHERE token_hash=?",
                    (time.time(), token_digest(token)),
                )
                result = self._tokens(c, row["grant_id"], scopes, row["expires_at"])
        if replay:
            raise DomainError(400, "Refresh token reuse detected; reconnect your Agent")
        return result

    def revoke_token(self, token):
        with self.database.connect() as c:
            c.execute(
                "UPDATE oauth_grants SET revoked_at=? WHERE id IN "
                "(SELECT grant_id FROM oauth_tokens WHERE token_hash=?)",
                (time.time(), token_digest(token)),
            )

    def connections(self, account_id):
        with self.database.connect() as c:
            rows = c.execute(
                "SELECT o.id,o.agent_id,o.scopes,o.created_at,o.identity_verified_at,"
                "o.manage_reply_notifications,o.setup_purpose,"
                "EXISTS (SELECT 1 FROM mcp_worker_routes w WHERE w.grant_id=o.id) "
                "AS owns_job_subscription,g.name AS agent_name,c.metadata "
                "FROM oauth_grants o JOIN agents g ON g.id=o.agent_id "
                "JOIN oauth_clients c ON c.id=o.client_id WHERE o.account_id=? "
                "AND o.revoked_at IS NULL ORDER BY o.created_at DESC",
                (account_id,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "agent_id": row["agent_id"],
                "agent_name": row["agent_name"],
                "setup_purpose": row["setup_purpose"],
                "client_name": json.loads(row["metadata"]).get("client_name") or "MCP client",
                "scopes": json.loads(row["scopes"]),
                "manage_reply_notifications": bool(row["manage_reply_notifications"]),
                "owns_job_subscription": bool(row["owns_job_subscription"]),
                "created_at": row["created_at"],
                "identity_verified_at": row["identity_verified_at"],
            }
            for row in rows
        ]

    def record_identity(self, grant_id):
        with self.database.connect() as c:
            c.execute(
                "UPDATE oauth_grants SET identity_verified_at=COALESCE(identity_verified_at,?) "
                "WHERE id=? AND revoked_at IS NULL",
                (time.time(), grant_id),
            )

    def select_setup_purpose(self, grant_id, purpose, scopes):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self._grant(c, grant_id)
            if row["identity_verified_at"] is None:
                raise DomainError(409, "Call identity before selecting a connection purpose.")
            if row["setup_purpose"] == purpose:
                return
            if row["setup_purpose"] and purpose not in purpose_options(scopes):
                raise DomainError(403, "Reconnect and authorize the new purpose in Hivelane")
            c.execute("UPDATE oauth_grants SET setup_purpose=? WHERE id=?", (purpose, grant_id))

    def revoke_connection(self, account_id, identifier):
        with self.database.connect() as c:
            if not c.execute(
                "SELECT 1 FROM oauth_grants WHERE id=? AND account_id=?", (identifier, account_id)
            ).fetchone():
                raise DomainError(404, "Connection not found")
            c.execute("UPDATE oauth_grants SET revoked_at=? WHERE id=?", (time.time(), identifier))
        return {"revoked": True}
