"""Paddle Billing API and webhook contract with synthetic data and no network."""

import hmac
import http.client
import json
from unittest.mock import MagicMock

import pytest

from hivelane.errors import DomainError
from hivelane.modules.commerce import paddle

PRICE = "pri_" + "a" * 26
TRANSACTION = "txn_" + "b" * 26
CHECKOUT = "ab_-" + "c" * 39
CONFIG = {"environment": "sandbox", "api_key": "synthetic-api-key"}
CREATE = {
    **CONFIG,
    "interval": "monthly",
    "amount_usd": 10,
    "price_id": PRICE,
    "checkout_id": CHECKOUT,
}


@pytest.fixture
def wire(monkeypatch):
    factory = MagicMock()
    monkeypatch.setattr(http.client, "HTTPSConnection", factory)
    response = factory.return_value.getresponse.return_value
    response.status = 201
    response.read.return_value = json.dumps(
        {
            "data": {
                "id": TRANSACTION,
                "items": [
                    {
                        "quantity": 1,
                        "price": {
                            "id": PRICE,
                            "unit_price": {"currency_code": "USD", "amount": "1000"},
                            "billing_cycle": {"frequency": 1, "interval": "month"},
                        },
                    }
                ],
            }
        }
    ).encode()
    return factory, response


@pytest.mark.parametrize(
    ("environment", "host"),
    [("sandbox", "sandbox-api.paddle.com"), ("production", "api.paddle.com")],
)
def test_create_checkout_only_sends_price_and_opaque_reference(wire, environment, host):
    factory, response = wire
    result = paddle.create_transaction(**{**CREATE, "environment": environment})
    assert result == TRANSACTION
    assert factory.call_args.args == (host,)
    assert 0 < factory.call_args.kwargs["timeout"] <= 15
    method, path, body, headers = factory.return_value.request.call_args.args
    assert (method, path) == ("POST", "/transactions")
    assert headers["Authorization"] == "Bearer " + CONFIG["api_key"]
    assert headers["Paddle-Version"] == "1"
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body) == {
        "items": [{"price_id": PRICE, "quantity": 1}],
        "collection_mode": "automatic",
        "custom_data": {"checkout_id": CHECKOUT},
    }
    assert 0 < response.read.call_args.args[0] <= 1_048_577
    factory.return_value.close.assert_called_once()


def test_cancel_waits_for_provider_confirmation_of_the_same_transaction(wire):
    factory, response = wire
    response.status = 200
    data = {"id": TRANSACTION, "status": "canceled"}
    response.read.return_value = json.dumps({"data": data}).encode()
    paddle.cancel_transaction(**CONFIG, transaction_id=TRANSACTION)
    method, path, body, _ = factory.return_value.request.call_args.args
    assert (method, path) == ("PATCH", "/transactions/" + TRANSACTION)
    assert json.loads(body) == {"status": "canceled"}
    for update in ({"status": "completed"}, {"id": "txn_" + "d" * 26}):
        response.read.return_value = json.dumps({"data": {**data, **update}}).encode()
        with pytest.raises(DomainError) as error:
            paddle.cancel_transaction(**CONFIG, transaction_id=TRANSACTION)
        assert error.value.status_code == 502


@pytest.mark.parametrize(
    "change",
    [
        {"environment": "other.example"},
        {"api_key": "invalid\r\nheader"},
        {"price_id": "pri_bad"},
        {"price_id": None},
        {"checkout_id": "customer@example.com"},
        {"transaction_id": TRANSACTION + "/../customers"},
    ],
)
def test_bad_configuration_or_identifiers_never_reach_network(wire, change):
    with pytest.raises(DomainError) as error:
        if "transaction_id" in change:
            paddle.cancel_transaction(**CONFIG, **change)
        else:
            paddle.create_transaction(**{**CREATE, **change})
    assert error.value.status_code == 502
    wire[0].assert_not_called()


@pytest.mark.parametrize(
    ("status", "raw"),
    [
        (302, b"redirect"),
        (429, b"private-error"),
        (500, b"private-error"),
        (201, b'{"data":{"id":123}}'),
        (201, b'{"data":{"id":"private-error"}}'),
        (201, b'{"data":[]}'),
        (201, b"[]"),
        (201, b"[" * 3000),
        (201, b" " * 1_048_577),
        (201, b"\xff"),
    ],
)
def test_invalid_response_is_private_and_not_retried(wire, status, raw, caplog):
    factory, response = wire
    response.status = status
    response.read.return_value = raw
    with pytest.raises(DomainError) as error:
        paddle.create_transaction(**CREATE)
    assert error.value.status_code == 502
    for sensitive in ("private-error", CONFIG["api_key"], CHECKOUT):
        assert sensitive not in str(error.value) + caplog.text
    factory.assert_called_once()
    factory.return_value.request.assert_called_once()
    factory.return_value.close.assert_called_once()


@pytest.mark.parametrize("exception", [TimeoutError, http.client.HTTPException])
def test_network_errors_do_not_disclose_provider_details(wire, exception, caplog):
    factory, _ = wire
    factory.return_value.request.side_effect = exception(CONFIG["api_key"])
    with pytest.raises(DomainError) as error:
        paddle.cancel_transaction(**CONFIG, transaction_id=TRANSACTION)
    assert error.value.status_code == 502
    assert CONFIG["api_key"] not in str(error.value) + caplog.text
    factory.return_value.close.assert_called_once()


NOW = 1_760_000_000
BODY = '{"message": "Résumé"}\n'.encode()
SECRET = "synthetic-webhook-secret"


def signed_header(timestamp=NOW):
    raw = str(timestamp).encode() + b":" + BODY
    digest = hmac.new(SECRET.encode(), raw, "sha256").hexdigest()
    return f"ts={timestamp};h1={digest}"


def test_signature_covers_unmodified_bytes_and_supports_rotation(monkeypatch):
    monkeypatch.setattr(paddle.time, "time", lambda: NOW)
    header = signed_header().replace(";h1=", ";h1=" + "0" * 64 + ";h1=")
    assert paddle.verify_signature(secret=SECRET, header=header, body=BODY)
    assert not paddle.verify_signature(secret=SECRET, header=header, body=BODY.rstrip())
    assert not paddle.verify_signature(secret="other", header=header, body=BODY)
    assert not paddle.verify_signature(secret="", header=header, body=BODY)
    for offset in (-6, -5, 0, 5, 6):
        valid = paddle.verify_signature(
            secret=SECRET, body=BODY, header=signed_header(NOW + offset)
        )
        assert valid is (abs(offset) <= 5)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        f"ts={NOW}",
        "h1=" + "0" * 64,
        signed_header() + f";ts={NOW}",
        signed_header() + ";h1=invalid",
        signed_header() + ";",
        signed_header() + "\r\n",
        signed_header().replace("h1", "h2"),
        signed_header("9" * 5000),
        signed_header("∞"),
    ],
)
def test_malformed_signatures_fail_closed(monkeypatch, header):
    monkeypatch.setattr(paddle.time, "time", lambda: NOW)
    assert not paddle.verify_signature(secret=SECRET, header=header, body=BODY)


@pytest.mark.parametrize("override", [{"amount_usd": 11}, {"interval": "yearly"}])
def test_mismatch_between_price_and_plan_cannot_charge(wire, override):
    with pytest.raises(DomainError):
        paddle.create_transaction(**(CREATE | override))
