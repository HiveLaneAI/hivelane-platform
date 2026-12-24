"""One-time Creem purchases. Never follow redirects, forward user details, or log payloads."""

import hmac
import http.client
import json
import re
from urllib.parse import urlencode

from hivelane.errors import DomainError

MAX_BYTES = 1_048_576


def _failure():
    return DomainError(502, "Creem could not confirm this checkout.")


def _request(config, method, path, payload=None):
    if not config.enabled:
        raise _failure()
    headers = {"x-api-key": config.api_key, "Content-Type": "application/json"}
    body = json.dumps(payload).encode() if payload is not None else None
    try:
        connection = http.client.HTTPSConnection(
            "api.creem.io" if config.live_enabled else "test-api.creem.io", timeout=10
        )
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


def _product(data, product, cents, mode):
    return (
        isinstance(data, dict)
        and data.get("id") == product
        and data.get("mode") == mode
        and data.get("billing_type") == "onetime"
        and data.get("currency") == "USD"
        and data.get("tax_mode") == "exclusive"
        and type(data.get("price")) is int
        and data["price"] == cents
    )


def check_product(config, product, cents):
    # The provider uses "prod" for the store we call live.
    mode = "prod" if config.live_enabled else "test"
    item = _request(config, "GET", "/v1/products/" + product)
    if not _product(item, product, cents, mode) or item.get("status") != "active":
        raise _failure()


def create(config, product, cents, ref, origin):
    """Submit once after the catalog check and durable intent marker."""
    session = _request(
        config,
        "POST",
        "/v1/checkouts",
        dict(
            product_id=product,
            request_id=ref,
            units=1,
            success_url=origin + "/api/v1/credits/top-ups/return/" + ref,
        ),
    )
    return _pending(config, session, product, cents, ref)


def recover(config, product, cents, ref, checkout_id):
    """Creem accepts the provider checkout ID, not our tracking reference, for GET."""
    if not _id(checkout_id, "ch"):
        raise _failure()
    session = _request(config, "GET", "/v1/checkouts?" + urlencode({"checkout_id": checkout_id}))
    if session.get("id") != checkout_id:
        raise _failure()
    # A compact response is only safe when it directly answers our own POST.
    if not {"request_id", "mode", "units"}.issubset(session):
        raise _failure()
    return _pending(config, session, product, cents, ref)


def _pending(config, session, product, cents, ref):
    mode = "prod" if config.live_enabled else "test"
    identifier = session.get("id")
    url = session.get("checkout_url")
    # The one-time guide also documents a compact response containing only
    # id, product_id, status and checkout_url. The authenticated API origin
    # and preceding catalog check bind this response to the chosen product.
    supplied = session.get("product", session.get("product_id"))
    units = session.get("units", 1)
    if not (
        _id(identifier, "ch")
        and session.get("mode", mode) == mode
        and session.get("status") == "pending"
        and session.get("request_id", ref) == ref
        and session.get("product_id", product) == product
        and (supplied == product or _product(supplied, product, cents, mode))
        and type(units) is int
        and units == 1
        and isinstance(url, str)
    ):
        raise _failure()
    allowed = {f"https://checkout.creem.io/{identifier}"}
    for host in ("creem.io", "www.creem.io"):
        prefix = f"https://{host}" + ("/test" if config.test_enabled else "") + "/checkout/"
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


def verified_event(raw, headers, secret, environment):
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
    mode = "prod" if environment == "live" else "test"
    if event["eventType"] == "refund.created":
        return _verified_refund(event, mode)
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
        and session.get("mode") == mode
        and session.get("status") == "completed"
        and type(session.get("units")) is int
        and session["units"] == 1
        and session.get("subscription") is None
    ):
        raise DomainError(400, "Invalid checkout.")
    return event


def _verified_refund(event, mode):
    obj = event.get("object")
    if not isinstance(obj, dict):
        raise DomainError(400, "Invalid refund.")
    txn = obj.get("transaction")
    if not (
        _id(event.get("id"), "evt")
        and _id(obj.get("id"), "ref")
        and obj.get("mode", mode) == mode
        and obj.get("status") == "succeeded"
        and isinstance(txn, dict)
        and txn.get("mode") == mode
        and _id(txn.get("id"), "tran")
        and (txn.get("order") is None or _id(txn.get("order"), "ord"))
        and obj.get("refund_currency") == txn.get("currency")
        and isinstance(txn.get("currency"), str)
    ):
        raise DomainError(400, "Invalid refund.")
    return event


def paid_order(session, quote):
    """This catalog is USD, one-time, tax exclusive, one unit, and has no discounts."""
    mode = "prod" if quote["mode"] == "live" else "test"
    order = session.get("order")
    product = quote["product"]
    cents = quote["price_cents"]
    if not (
        _product(session.get("product"), product, cents, mode)
        and isinstance(order, dict)
        and order.get("mode") == mode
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
        and 0 <= order["tax_amount"] < 2**63 - cents
        and order["amount_due"] == order["amount_paid"] == cents + order["tax_amount"]
    ):
        raise DomainError(409, "Payment does not match the order.")
    return order
