"""Creem Test Mode only. Never follow redirects, forward user details, or log payloads."""

import hmac
import http.client
import json
import re

from hivelane.errors import DomainError

MAX_BYTES = 1_048_576


def _failure():
    return DomainError(502, "Creem could not confirm this test checkout.")


def _request(config, method, path, payload=None):
    if not config.test_enabled:
        raise _failure()
    headers = {"x-api-key": config.api_key, "Content-Type": "application/json"}
    body = json.dumps(payload).encode() if payload is not None else None
    try:
        connection = http.client.HTTPSConnection("test-api.creem.io", timeout=10)
        try:
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            if response.status not in (200, 201):
                raise _failure()
            raw = response.read(MAX_BYTES + 1)
        finally:
            connection.close()
        if len(raw) <= MAX_BYTES:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        pass
    raise _failure()


def _id(value, prefix):
    return isinstance(value, str) and re.fullmatch(prefix + r"_[a-zA-Z0-9_-]{1,128}", value)


def _product(data, product, cents):
    return (
        isinstance(data, dict)
        and data.get("id") == product
        and data.get("mode") == "test"
        and data.get("billing_type") == "onetime"
        and data.get("currency") == "USD"
        and data.get("tax_mode") == "exclusive"
        and type(data.get("price")) is int
        and data["price"] == cents
    )


def create(config, product, cents, ref, origin):
    # Pin the test catalog before requesting even a sandbox URL.
    item = _request(config, "GET", "/v1/products/" + product)
    if not _product(item, product, cents) or item.get("status") != "active":
        raise _failure()
    session = _request(
        config,
        "POST",
        "/v1/checkouts",
        dict(product_id=product, request_id=ref, units=1, success_url=origin + "/app#credits"),
    )
    identifier = session.get("id")
    url = session.get("checkout_url")
    # The one-time guide also documents a compact response containing only
    # id, product_id, status and checkout_url. The authenticated test origin
    # and preceding catalog check bind this response to the chosen product.
    supplied = session.get("product", session.get("product_id"))
    units = session.get("units", 1)
    if not (
        _id(identifier, "ch")
        and session.get("mode", "test") == "test"
        and session.get("status") == "pending"
        and session.get("request_id", ref) == ref
        and session.get("product_id", product) == product
        and (supplied == product or _product(supplied, product, cents))
        and type(units) is int
        and units == 1
        and isinstance(url, str)
    ):
        raise _failure()
    allowed = {f"https://checkout.creem.io/{identifier}"}
    for host in ("creem.io", "www.creem.io"):
        prefix = f"https://{host}/test/checkout/"
        allowed.update(
            (
                prefix + identifier,
                prefix + product + "/" + identifier,
                prefix + product + "?checkout_id=" + identifier,
            )
        )
    if url not in allowed:
        raise _failure()
    return identifier, url


def verified_event(raw, headers, secret):
    if (
        not secret
        or len(headers) != 1
        or not re.fullmatch(r"[a-fA-F0-9]{64}", headers[0])
        or not (
            hmac.compare_digest(
                hmac.digest(secret.encode(), raw, "sha256"), bytes.fromhex(headers[0])
            )
        )
    ):
        raise DomainError(401, "Invalid webhook signature.")
    try:
        event = json.loads(raw)
    except (ValueError, RecursionError):
        raise DomainError(400, "Malformed Creem event.") from None
    if not isinstance(event, dict) or not isinstance(event.get("eventType"), str):
        raise DomainError(400, "Malformed Creem event.")
    if event["eventType"] != "checkout.completed":
        return None
    session = event.get("object")
    if not (
        _id(event.get("id"), "evt")
        and isinstance(session, dict)
        and _id(session.get("id"), "ch")
        and isinstance(session.get("request_id"), str)
        and re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
            session["request_id"],
        )
        and session.get("mode") == "test"
        and session.get("status") == "completed"
        and type(session.get("units")) is int
        and session["units"] == 1
        and session.get("subscription") is None
    ):
        raise DomainError(400, "Invalid test checkout.")
    return event


def paid_order(session, quote):
    """This catalog is USD, one-time, tax exclusive, one unit, and has no discounts."""
    order = session.get("order")
    product = quote["product"]
    cents = quote["price_cents"]
    if not (
        _product(session.get("product"), product, cents)
        and isinstance(order, dict)
        and order.get("mode") == "test"
        and _id(order.get("id"), "ord")
        and _id(order.get("transaction"), "tran")
        and order.get("product") == product
        and order.get("currency") == "USD"
        and order.get("type") == "onetime"
        and order.get("status") == "paid"
        and all(
            type(order.get(k)) is int
            for k in ("amount", "tax_amount", "sub_total", "amount_due", "amount_paid")
        )
        and order["amount"] == order["sub_total"] == cents
        and order["tax_amount"] >= 0
        and order["amount_due"] == order["amount_paid"] == cents + order["tax_amount"]
    ):
        raise DomainError(409, "Payment does not match the test order.")
    return order
