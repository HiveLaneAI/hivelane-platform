"""Read profile details and selected address-book fields from Google's People API."""

import base64
import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from functools import partial
from urllib.parse import urlencode, urlsplit

from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import verify_oauth2_token

from hivelane.adapters.client import NoRedirect
from hivelane.config import GOOGLE_PROFILE_CALLBACK
from hivelane.errors import DomainError
from hivelane.modules.identity.email_access import normalize_email

PROFILE_SCOPE = "https://www.googleapis.com/auth/userinfo.profile"
EMAIL_SCOPE = "https://www.googleapis.com/auth/userinfo.email"
CONTACTS_SCOPE = "https://www.googleapis.com/auth/contacts.readonly"
AUTHORIZATION = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
PEOPLE = "https://people.googleapis.com/v1/people/me"
MAX_RESPONSE = 2_000_000
CONTACT_PAGE_SIZE = 500
CONTACT_PAGE_LIMIT = 128  # Fail without replacing a complete import if Google loops or exceeds it.


def google_photo(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if (
        parts.scheme == "https"
        and re.fullmatch(r"(?:[a-z0-9-]+\.)+googleusercontent\.com", parts.netloc)
        and not any(ord(char) < 33 or char == "\\" for char in value)
    ):
        return value
    return None


def primary_values(person, field, key):
    if not isinstance(person, dict):
        raise DomainError(502, "Google returned an unexpected response.")
    entries = person.get(field) or []
    if not isinstance(entries, list):
        raise DomainError(502, "Google returned an unexpected response.")
    ordered = sorted(
        (entry for entry in entries if isinstance(entry, dict)),
        key=lambda entry: (
            not (isinstance(metadata := entry.get("metadata"), dict) and metadata.get("primary"))
        ),
    )
    return [value.strip() for entry in ordered if isinstance(value := entry.get(key), str)]


class GooglePeople:
    def __init__(self, settings):
        self.settings = settings

    @property
    def enabled(self):
        return bool(
            self.settings.google_profile_origin
            and self.settings.google_profile_client_id
            and self.settings.google_profile_client_secret
        )

    @property
    def callback(self):
        return self.settings.google_profile_origin + GOOGLE_PROFILE_CALLBACK

    def authorize(self, state, verifier, include_contacts=False, *, nonce=None):
        digest = hashlib.sha256(verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        scopes = [PROFILE_SCOPE]
        if nonce or include_contacts:
            scopes.extend(("openid", EMAIL_SCOPE))
        if include_contacts:
            scopes.append(CONTACTS_SCOPE)
        return (
            AUTHORIZATION
            + "?"
            + urlencode(
                {
                    "client_id": self.settings.google_profile_client_id,
                    "redirect_uri": self.callback,
                    "response_type": "code",
                    "access_type": "offline" if include_contacts else "online",
                    "prompt": "consent select_account" if include_contacts else "select_account",
                    "state": state,
                    "scope": " ".join(scopes),
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    **({"nonce": nonce} if nonce else {}),
                }
            )
        )

    @staticmethod
    def request(url, *, token=None, data=None):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            url, data=urlencode(data).encode() if data is not None else None, headers=headers
        )
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=8) as response:
                raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE or not isinstance(result := json.loads(raw), dict):
                raise ValueError()
            return result
        except urllib.error.HTTPError as error:
            with error:
                detail = error.read(4096)
            if data and data.get("grant_type") == "refresh_token" and error.code == 400:
                try:
                    reason = json.loads(detail).get("error")
                except (ValueError, AttributeError):
                    reason = None
                if reason == "invalid_grant":
                    raise DomainError(401, "Reconnect Google Contacts.") from None
            if token and error.code == 401:
                raise DomainError(401, "Reconnect Google Contacts.") from None
            if token and error.code == 403:
                try:
                    failure = json.loads(detail)["error"]
                    reasons = {
                        item.get("reason")
                        for item in [*failure.get("errors", []), *failure.get("details", [])]
                        if isinstance(item, dict)
                    }
                except (ValueError, TypeError, KeyError, AttributeError):
                    reasons = set()
                if reasons & {"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}:
                    raise DomainError(403, "Reconnect Google Contacts.") from None
            raise DomainError(502, "Google is temporarily unavailable.") from None
        except (OSError, ValueError):
            raise DomainError(502, "Google could not complete the import. Try again.") from None

    def exchange(self, code, verifier):
        return self.request(
            TOKEN,
            data={
                "client_id": self.settings.google_profile_client_id,
                "client_secret": self.settings.google_profile_client_secret,
                "redirect_uri": self.callback,
                "code": code,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
            },
        )

    @staticmethod
    def revoke(refresh_token):
        request = urllib.request.Request(
            "https://oauth2.googleapis.com/revoke",
            data=urlencode({"token": refresh_token}).encode(),
        )
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=5):
                return True
        except urllib.error.HTTPError as error:
            with error:
                return error.code == 400 and b"invalid_token" in error.read(4096)
        except OSError:
            return False

    def refresh(self, refresh_token):
        grant = self.request(
            TOKEN,
            data={
                "client_id": self.settings.google_profile_client_id,
                "client_secret": self.settings.google_profile_client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )
        if not isinstance(grant.get("access_token"), str) or not grant["access_token"]:
            raise DomainError(502, "Google returned an incomplete credential.")
        if "scope" in grant and CONTACTS_SCOPE not in grant["scope"].split():
            raise DomainError(403, "Reconnect Google Contacts.")
        return grant

    def verified_identity(self, grant, nonce):
        token = grant.get("id_token")
        if not isinstance(token, str) or not token:
            raise DomainError(502, "Google did not return a sign-in credential.")
        try:
            identity = verify_oauth2_token(
                token, partial(GoogleRequest(), timeout=8), self.settings.google_profile_client_id
            )
        except (GoogleAuthError, ValueError):
            raise DomainError(401, "Google sign-in could not be verified. Try again.") from None
        subject = identity.get("sub")
        if not isinstance(subject, str) or not 1 <= len(subject) <= 255:
            raise DomainError(401, "Google did not verify this identity.")
        if identity.get("nonce") != nonce:
            raise DomainError(401, "Google sign-in could not be verified. Try again.")
        email = identity.get("email")
        if not isinstance(email, str) or identity.get("email_verified") is not True:
            raise DomainError(403, "Sign in with a Google account that has a verified email.")
        email = normalize_email(email)
        authoritative = email.endswith("@gmail.com") or bool(identity.get("hd"))
        name = identity.get("name")
        return (
            subject,
            email,
            authoritative,
            name.strip()[:72] if isinstance(name, str) else "",
            google_photo(identity.get("picture")),
        )

    def fetch(self, code, verifier, include_contacts):
        return self.fetch_grant(self.exchange(code, verifier), include_contacts)

    def fetch_grant(self, grant, include_contacts):
        token, scope = grant.get("access_token"), grant.get("scope")
        if not isinstance(token, str) or not token or not isinstance(scope, str):
            raise DomainError(502, "Google returned an unexpected authorization response.")
        scopes = set(scope.split())
        if PROFILE_SCOPE not in scopes and "profile" not in scopes:
            raise DomainError(403, "Grant Google profile access to import your details.")
        if include_contacts and CONTACTS_SCOPE not in scopes:
            raise DomainError(403, "Grant Google Contacts access or import your profile only.")
        person = self.request(PEOPLE + "?personFields=names,biographies,photos", token=token)
        names = primary_values(person, "names", "displayName")
        bios = primary_values(person, "biographies", "value")
        contacts, more = self.contacts(token) if include_contacts else ([], False)
        email = None
        if include_contacts and (EMAIL_SCOPE in scopes or "email" in scopes):
            identity = self.request(USERINFO, token=token)
            address = identity.get("email")
            if (
                identity.get("email_verified") is True
                and isinstance(address, str)
                and address.strip().lower().endswith("@gmail.com")
            ):
                try:
                    email = normalize_email(address)
                except DomainError:
                    pass
        return {
            "display_name": next(iter(names), "")[:72],
            "photo_url": google_photo(next(iter(primary_values(person, "photos", "url")), "")),
            "bio": next(iter(bios), "")[:240],
            "contacts_included": bool(include_contacts),
            "contact_emails": contacts,
            "refresh_token": grant.get("refresh_token") if include_contacts else None,
            "verified_gmail": email,
            "has_more_contacts": more,
        }

    def contacts(self, token):
        emails = set()
        page = ""
        deadline = time.monotonic() + 90
        for _ in range(CONTACT_PAGE_LIMIT):
            if time.monotonic() >= deadline:
                raise DomainError(502, "Google Contacts took too long. Try again later.")
            query = {
                "personFields": "emailAddresses",
                "sources": "READ_SOURCE_TYPE_CONTACT",
                "pageSize": CONTACT_PAGE_SIZE,
            }
            if page:
                query["pageToken"] = page
            result = self.request(PEOPLE + "/connections?" + urlencode(query), token=token)
            people = result.get("connections", [])
            if not isinstance(people, list) or len(people) > CONTACT_PAGE_SIZE:
                raise DomainError(502, "Google returned an unexpected contact list.")
            for person in people:
                for value in primary_values(person, "emailAddresses", "value"):
                    try:
                        emails.add(normalize_email(value))
                    except DomainError:
                        continue
            page = result.get("nextPageToken") or ""
            if not isinstance(page, str):
                raise DomainError(502, "Google returned an unexpected contact list.")
            if not page:
                break
        if page:
            raise DomainError(502, "Google did not return a complete contact list.")
        return emails, False
