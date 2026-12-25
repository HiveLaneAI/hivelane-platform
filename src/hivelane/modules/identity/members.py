import time
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.infrastructure.rate_limits import rate_limit
from hivelane.modules.commerce.turns import grant_signup
from hivelane.modules.identity.service import Auth
from hivelane.security import DUMMY_PASSWORD, PASSWORDS


def create_member(connection, username, name, email, *, password_hash=DUMMY_PASSWORD):
    account_id, agent_id = str(uuid4()), str(uuid4())
    connection.execute(
        "INSERT INTO accounts(id,username,password_hash,created_at,must_change_password) "
        "VALUES (?,?,?,?,0)",
        (account_id, username, password_hash, time.time()),
    )
    connection.execute(
        "INSERT INTO account_preferences(account_id,password_set) VALUES (?,?)",
        (account_id, password_hash != DUMMY_PASSWORD),
    )
    # A personal inbox identity starts outside the service directory.
    connection.execute(
        "INSERT INTO agents(id,account_id,name,directory_visible) VALUES (?,?,?,0)",
        (agent_id, account_id, name),
    )
    connection.execute("UPDATE accounts SET default_agent_id=? WHERE id=?", (agent_id, account_id))
    connection.execute(
        "INSERT INTO account_profiles(account_id,email,display_name) VALUES (?,?,?)",
        (account_id, email, name),
    )
    if email:
        connection.execute(
            "UPDATE contact_requests SET recipient_id=? WHERE target=? AND recipient_id IS NULL",
            (account_id, email),
        )
    grant_signup(connection, account_id)
    return account_id


def register_password(database, settings, username, password, peer):
    if not settings.password_signup_enabled:
        raise DomainError(403, "Password registration is unavailable on this server.")
    rate_limit(database, "password-signup:" + peer, 10, 3600)
    if username in settings.admin_users:
        raise DomainError(409, "That User ID is already taken.")
    password_hash = PASSWORDS.hash(password)
    with database.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT 1 FROM accounts WHERE username=?", (username,)).fetchone():
            raise DomainError(409, "That User ID is already taken.")
        account_id = create_member(
            connection, username, username, None, password_hash=password_hash
        )
        return Auth.start_session(connection, account_id, method="password", registered=True)
