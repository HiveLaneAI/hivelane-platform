import hashlib
import secrets

from pwdlib import PasswordHash


def token_digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


PASSWORDS = PasswordHash.recommended()
# Hash once so unknown users still perform a password verification.
DUMMY_PASSWORD = PASSWORDS.hash(secrets.token_urlsafe(32))
