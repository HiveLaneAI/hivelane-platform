"""Paddle Billing transactions and webhook authentication. Never log provider payloads."""

import hmac
import http.client
import json
import re
import time

from hivelane.errors import DomainError

_HOSTS = {"sandbox": "sandbox-api.paddle.com", "production": "api.paddle.com"}
_MAX_RESPONSE = 1_048_576
_SIGNATURE_TOLERANCE = 5
_TRANSACTION = r"txn_[a-z0-9]{26}"


def _matches(pattern: str, value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _failure() -> DomainError:
    return DomainError(502, "Paddle could not confirm the transaction.")


def _request(
    environment: str, api_key: str, method: str, path: str, payload: dict, expected_status: int
) -> dict:
    if not isinstance(environment, str) or environment not in _HOSTS:
        raise _failure()
    if not _matches(r"[!-~]{1,512}", api_key):
        raise _failure()
    headers = {
        "Authorization": "Bearer " + api_key,
        "Content-Type": "application/json",
        "Paddle-Version": "1",
    }
    # Direct TLS to a fixed origin. Do not redirect or retry a possible purchase.
    try:
        connection = http.client.HTTPSConnection(_HOSTS[environment], timeout=10)
        try:
            connection.request(method, path, json.dumps(payload).encode(), headers)
            response = connection.getresponse()
            if response.status != expected_status:
                raise _failure()
            raw = response.read(_MAX_RESPONSE + 1)
        finally:
            connection.close()
        if len(raw) > _MAX_RESPONSE:
            raise _failure()
        document = json.loads(raw)
        if isinstance(document, dict) and isinstance(document.get("data"), dict):
            return document["data"]
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        pass
    raise _failure()


def create_transaction(
    *,
    environment: str,
    api_key: str,
    price_id: str,
    checkout_id: str,
    interval: str,
    amount_usd: int,
) -> str:
    """Start an automatic checkout with a server-issued, opaque 32-byte reference."""
    if not _matches(r"pri_[a-z0-9]{26}", price_id) or not _matches(
        r"[a-zA-Z0-9_-]{43}", checkout_id
    ):
        raise _failure()
    payload = {
        "items": [{"price_id": price_id, "quantity": 1}],
        "collection_mode": "automatic",
        "custom_data": {"checkout_id": checkout_id},
    }
    data = _request(environment, api_key, "POST", "/transactions", payload, 201)
    # Refuse a catalog misconfiguration before exposing a payable checkout.
    try:
        [item] = data["items"]
        price = item["price"]
        cycle = price["billing_cycle"]
        unit = price["unit_price"]
        if (
            item["quantity"] != 1
            or price["id"] != price_id
            or cycle["frequency"] != 1
            or cycle["interval"] != {"monthly": "month", "yearly": "year"}[interval]
            or unit["currency_code"] != "USD"
            or unit["amount"] != str(amount_usd * 100)
            or price.get("trial_period") is not None
        ):
            raise _failure()
    except (KeyError, TypeError, ValueError, AttributeError):
        raise _failure() from None
    if not _matches(_TRANSACTION, data.get("id")):
        raise _failure()
    return data["id"]


def cancel_transaction(*, environment: str, api_key: str, transaction_id: str) -> None:
    """Allow a replacement checkout only after Paddle confirms cancellation."""
    if not _matches(_TRANSACTION, transaction_id):
        raise _failure()
    data = _request(
        environment,
        api_key,
        "PATCH",
        "/transactions/" + transaction_id,
        {"status": "canceled"},
        200,
    )
    if data.get("id") != transaction_id or data.get("status") != "canceled":
        raise _failure()


def verify_signature(*, secret: str, body: bytes, header: str) -> bool:
    """Check the exact bytes and timestamp. The caller must also deduplicate event IDs."""
    if not _matches(r"[!-~]{1,512}", secret) or not isinstance(body, bytes):
        return False
    if not isinstance(header, str) or len(header) > 4096:
        return False
    timestamp = None
    signatures = []
    for part in header.split(";"):
        name, _, value = part.strip(" \t").partition("=")
        if name == "ts" and timestamp is None and re.fullmatch(r"[0-9]{1,12}", value):
            timestamp = value
        elif name == "h1" and re.fullmatch(r"[0-9A-Fa-f]{64}", value):
            signatures.append(bytes.fromhex(value))
        else:
            return False
    if timestamp is None or abs(int(time.time()) - int(timestamp)) > _SIGNATURE_TOLERANCE:
        return False
    mac = hmac.new(secret.encode(), timestamp.encode() + b":", "sha256")
    mac.update(body)
    expected = mac.digest()
    return any(hmac.compare_digest(expected, signature) for signature in signatures)
