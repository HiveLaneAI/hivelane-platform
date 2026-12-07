"""Read the consenting account's name and eligible Facebook friends."""

import hmac
import json
import urllib.request
from urllib.parse import urlencode

from hivelane.adapters.client import NoRedirect
from hivelane.config import FACEBOOK_PROFILE_CALLBACK
from hivelane.errors import DomainError

GRAPH_VERSION = "v27.0"
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
AUTHORIZATION = f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth"
PROFILE_SCOPE = "public_profile"
FRIENDS_SCOPE = "user_friends"
MAX_RESPONSE = 1_000_000
FRIEND_PAGE_SIZE = 100
FRIEND_PAGE_LIMIT = 5


def graph_rows(result):
    rows = result.get("data")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise DomainError(502, "Facebook returned an unexpected response.")
    return rows


class FacebookProfile:
    def __init__(self, settings):
        self.settings = settings

    @property
    def enabled(self):
        return bool(
            self.settings.facebook_profile_origin
            and self.settings.facebook_app_id
            and self.settings.facebook_app_secret
        )

    @property
    def callback(self):
        return self.settings.facebook_profile_origin + FACEBOOK_PROFILE_CALLBACK

    def authorize(self, state, include_friends):
        params = {
            "client_id": self.settings.facebook_app_id,
            "redirect_uri": self.callback,
            "state": state,
            "response_type": "code",
            "scope": PROFILE_SCOPE,
        }
        if include_friends:
            params["scope"] += "," + FRIENDS_SCOPE
            params["auth_type"] = "rerequest"
        return AUTHORIZATION + "?" + urlencode(params)

    @staticmethod
    def request(url, *, token=None):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=8) as response:
                raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE or not isinstance(result := json.loads(raw), dict):
                raise ValueError()
            return result
        except (OSError, ValueError):
            raise DomainError(502, "Facebook could not complete the import. Try again.") from None

    def graph(self, path, token, **params):
        secret = self.settings.facebook_app_secret.encode()
        proof = hmac.new(secret, token.encode(), "sha256").hexdigest()
        url = GRAPH + path + "?" + urlencode({"appsecret_proof": proof, **params})
        return self.request(url, token=token)

    def fetch(self, code, include_friends):
        query = urlencode(
            {
                "client_id": self.settings.facebook_app_id,
                "client_secret": self.settings.facebook_app_secret,
                "redirect_uri": self.callback,
                "code": code,
            }
        )
        grant = self.request(GRAPH + "/oauth/access_token?" + query)
        token = grant.get("access_token")
        if not isinstance(token, str) or not token:
            raise DomainError(502, "Facebook returned an unexpected authorization response.")
        profile = self.graph("/me", token, fields="name")
        name = profile.get("name")
        if not isinstance(name, str) or not name.strip():
            raise DomainError(502, "Facebook did not return a profile name.")

        friends, has_more = [], False
        if include_friends:
            permissions = graph_rows(self.graph("/me/permissions", token))
            if not any(
                row.get("permission") == FRIENDS_SCOPE and row.get("status") == "granted"
                for row in permissions
            ):
                raise DomainError(403, "Grant Facebook friends access or import your name only.")
            friends, has_more = self.friends(token)
        return {
            "display_name": name.strip()[:72],
            "friends_included": bool(include_friends),
            "friends": friends,
            "has_more_friends": has_more,
        }

    def friends(self, token):
        friends = []
        params = {"fields": "name", "limit": FRIEND_PAGE_SIZE}
        for _ in range(FRIEND_PAGE_LIMIT):
            page = self.graph("/me/friends", token, **params)
            rows = graph_rows(page)
            if len(rows) > FRIEND_PAGE_SIZE:
                raise DomainError(502, "Facebook returned an unexpected friend list.")
            for person in rows:
                name = person.get("name")
                if isinstance(name, str) and name.strip():
                    friends.append(name.strip()[:120])
            paging = page.get("paging") or {}
            if not isinstance(paging, dict):
                raise DomainError(502, "Facebook returned unexpected pagination.")
            if not paging.get("next"):
                return friends, False
            # Rebuild the request on the Graph endpoint. Use only the provider's cursor.
            cursors = paging.get("cursors")
            after = cursors.get("after") if isinstance(cursors, dict) else None
            if not isinstance(after, str) or not 1 <= len(after) <= 4096:
                raise DomainError(502, "Facebook returned unexpected pagination.")
            params["after"] = after
        return friends, True
