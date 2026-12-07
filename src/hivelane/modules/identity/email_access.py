import hmac
import re
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage
from uuid import uuid4

from hivelane.errors import DomainError
from hivelane.modules.identity.service import Auth
from hivelane.security import DUMMY_PASSWORD, token_digest

CODE_SECONDS = 600
RATE_WINDOW = 900
EMAIL = re.compile(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+")


def normalize_email(value: str) -> str:
    email = value.strip().lower()
    if len(email) > 254 or not EMAIL.fullmatch(email):
        raise DomainError(422, "Enter a valid email address.")
    return email


def create_member(connection, username, name, email):
    account_id, agent_id = str(uuid4()), str(uuid4())
    connection.execute(
        "INSERT INTO accounts(id,username,password_hash,created_at,must_change_password) "
        "VALUES (?,?,?,?,0)",
        (account_id, username, DUMMY_PASSWORD, time.time()),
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
    return account_id


class EmailAccess:
    def __init__(self, database, settings):
        self.database = database
        self.settings = settings

    @property
    def enabled(self):
        return bool(
            self.settings.email_auth_secret and self.settings.smtp_host and self.settings.smtp_from
        )

    def require_enabled(self):
        if not self.enabled:
            raise DomainError(503, "Email sign-in and registration are unavailable on this server.")

    def signature(self, value):
        return hmac.new(
            self.settings.email_auth_secret.encode(), value.encode(), "sha256"
        ).hexdigest()

    def send_code(self, email, code):
        message = EmailMessage()
        message["From"] = self.settings.smtp_from
        message["To"] = email
        message["Subject"] = "Your Hivelane verification code"
        message.set_content(f"Your Hivelane verification code is {code}. It expires in 10 minutes.")
        with smtplib.SMTP_SSL(
            self.settings.smtp_host,
            self.settings.smtp_port,
            timeout=10,
            context=ssl.create_default_context(),
        ) as client:
            if self.settings.smtp_username:
                client.login(self.settings.smtp_username, self.settings.smtp_password or "")
            client.send_message(message)

    def start(self, email, purpose, client):
        self.require_enabled()
        email = normalize_email(email)
        now = time.time()
        identifier = secrets.token_urlsafe(24)
        code = f"{secrets.randbelow(1_000_000):06d}"
        client_hash = self.signature(f"client:{client}")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "DELETE FROM email_challenges WHERE created_at<=?", (now - RATE_WINDOW,)
            )
            recent = connection.execute(
                "SELECT COUNT(*),MAX(created_at) FROM email_challenges WHERE email=?", (email,)
            ).fetchone()
            client_count = connection.execute(
                "SELECT COUNT(*) FROM email_challenges WHERE client_hash=?", (client_hash,)
            ).fetchone()[0]
            if client_count >= 30 or recent[0] >= 5 or (recent[1] and recent[1] > now - 45):
                raise DomainError(429, "Please wait before requesting another email code.")
            connection.execute(
                """INSERT INTO email_challenges
                   (id,email,purpose,client_hash,code_hash,created_at,expires_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    identifier,
                    email,
                    purpose,
                    client_hash,
                    self.signature(f"code:{identifier}:{code}"),
                    now,
                    now + CODE_SECONDS,
                ),
            )
        try:
            self.send_code(email, code)
        except (OSError, smtplib.SMTPException, ValueError):
            with self.database.connect() as connection:
                connection.execute(
                    "UPDATE email_challenges SET expires_at=0 WHERE id=?", (identifier,)
                )
            raise DomainError(503, "Unable to send the email code. Try again later.") from None
        return {"challenge_id": identifier}

    def verify(self, identifier, code):
        self.require_enabled()
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM email_challenges WHERE id=? AND expires_at>? "
                "AND attempts<5 AND verified_hash IS NULL",
                (identifier, time.time()),
            ).fetchone()
            if not row:
                raise DomainError(400, "This code is no longer valid. Request a new code.")
            if not hmac.compare_digest(
                row["code_hash"], self.signature(f"code:{identifier}:{code}")
            ):
                connection.execute(
                    "UPDATE email_challenges SET attempts=attempts+1 WHERE id=?", (identifier,)
                )
                result = None
            else:
                owner = connection.execute(
                    "SELECT account_id FROM account_profiles WHERE email=?", (row["email"],)
                ).fetchone()
                if row["purpose"] == "register" and owner:
                    raise DomainError(409, "This email is already registered. Sign in using email.")
                if row["purpose"] == "login":
                    if not owner:
                        raise DomainError(
                            400, "This email has no account. Choose Sign up to continue."
                        )
                    connection.execute(
                        "UPDATE email_challenges SET expires_at=0 WHERE id=?", (identifier,)
                    )
                    result = {"session": Auth.issue(connection, owner[0], "owner")}
                else:
                    verified = secrets.token_urlsafe(32)
                    connection.execute(
                        "UPDATE email_challenges SET verified_hash=? WHERE id=?",
                        (token_digest(verified), identifier),
                    )
                    result = {"registration_token": verified}
        if result is None:
            raise DomainError(400, "That code does not match.")
        return result

    def register(self, token, username, name):
        self.require_enabled()
        if username in self.settings.admin_users:
            raise DomainError(409, "That User ID is already taken.")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            claim = connection.execute(
                "SELECT id,email FROM email_challenges WHERE verified_hash=? "
                "AND purpose='register' AND expires_at>?",
                (token_digest(token), time.time()),
            ).fetchone()
            if not claim:
                raise DomainError(400, "Verify your email again to continue.")
            if connection.execute(
                "SELECT 1 FROM accounts WHERE username=?", (username,)
            ).fetchone():
                raise DomainError(409, "That User ID is already taken.")
            if connection.execute(
                "SELECT 1 FROM account_profiles WHERE email=?", (claim["email"],)
            ).fetchone():
                raise DomainError(409, "This email is already registered. Sign in using email.")
            account_id = create_member(connection, username, name, claim["email"])
            connection.execute(
                "UPDATE email_challenges SET expires_at=0,verified_hash=NULL WHERE id=?",
                (claim["id"],),
            )
            return Auth.issue(connection, account_id, "owner")
