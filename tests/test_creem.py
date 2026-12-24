"""One-time sandbox orders. No provider, token, or customer data is needed."""

import hmac
import http.client
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from test_account_settings import sign_in

from hivelane.config import Creem
from hivelane.modules.commerce import topups, turns

ROOT = "/api/v1/credits/top-ups"
PAY = ROOT + "/checkout"
HOOK = ROOT + "/webhook"
WORK = "/api/v1/hosted/workspace"
KEY = "creem_test_" + "k" * 32
SECRET = "whsec_" + "w" * 32
PACKS = [
    dict(id="starter", credits=100, price_cents=1000, currency="USD"),
    dict(id="standard", credits=275, price_cents=2500, currency="USD"),
    dict(id="plus", credits=600, price_cents=5000, currency="USD"),
]
CONFIG = dict(
    api_key=KEY,
    webhook_secret=SECRET,
    starter="prod_starter",
    standard="prod_standard",
    plus="prod_plus",
    test_enabled=True,
)
DATA = dict(pack_id="standard", request_id="local-test-order")
SITE = "http://127.0.0.1:8080"


def send(client, event, key=SECRET, *, suffix=b""):
    raw = json.dumps(event, indent=1).encode()
    signature = hmac.digest(key.encode(), raw, "sha256").hex()
    return client.post(HOOK, headers={"creem-signature": signature}, content=raw + suffix)


def test_closed_by_default(pilot, monkeypatch):
    client, users, db = pilot
    stub = MagicMock()
    monkeypatch.setattr(http.client, "HTTPSConnection", stub)
    assert client.get(ROOT).status_code == 401
    for kind in ("agent", "owner"):
        assert client.get(ROOT, headers=users["alice"][kind]).status_code == 403
        assert client.post(PAY, headers=users["alice"][kind], json=DATA).status_code == 403
    sign_in(client)
    assert client.get(ROOT).json() == dict(
        provider="creem", environment="disabled", enabled=False, packs=PACKS
    )
    owner = client.get("/api/me").json()["account_id"]
    headers = {"X-Hivelane-Account": owner}
    assert client.post(PAY, json=DATA, headers=headers).status_code == 503
    assert send(client, {}).status_code == 404
    stub.assert_not_called()
    with db.connect() as c:
        assert c.execute("SELECT count(*) FROM creem_checkouts").fetchone()[0] == 0


def test_forbid_live_keys_missing_config_or_live_instance(tmp_path, monkeypatch):
    from hivelane.config import Settings

    monkeypatch.setenv("HIVELANE_CREEM_TEST_ENABLED", "0")
    monkeypatch.setenv("HIVELANE_CREEM_API_KEY", KEY)
    assert not Creem.from_environment().test_enabled
    monkeypatch.setenv("HIVELANE_CREEM_TEST_ENABLED", "1")
    with pytest.raises(ValueError):
        Creem.from_environment()
    for invalid in [
        dict(api_key="creem_" + "k" * 32),
        dict(webhook_secret=""),
        dict(plus="prod_starter"),
        dict(standard="prod_x/../x"),
    ]:
        with pytest.raises(ValueError):
            Creem(**(CONFIG | invalid))
    config = Creem(**CONFIG)
    assert KEY not in repr(config) and SECRET not in repr(config)
    for origin in (None, "https://prod.example.com"):
        with pytest.raises(ValueError):
            Settings(data_dir=tmp_path, creem=config, site_origin=origin)


@pytest.fixture
def sandbox(pilot, monkeypatch):
    client, users, db = pilot
    app = client.app
    app.state.settings = replace(app.state.settings, creem=Creem(**CONFIG), site_origin=SITE)
    sign_in(client)
    owner = client.get("/api/me").json()["account_id"]
    client.headers.update({"X-Hivelane-Account": owner})
    calls = []
    options = {"product": {}, "checkout": {}}

    def connection(host, *, timeout):
        assert (
            host == ("api.creem.io" if options.get("live") else "test-api.creem.io")
            and 0 < timeout <= 15
        )
        wire = MagicMock()

        def request(method, path, body, headers):
            assert headers["x-api-key"] == (LIVE_KEY if options.get("live") else KEY)
            calls.append((method, path, json.loads(body) if body else {}))
            response = wire.getresponse.return_value
            response.status = 200
            if method == "GET" and path.startswith("/v1/checkouts?checkout_id="):
                checkout_id = path.removeprefix("/v1/checkouts?checkout_id=")
                pending = [
                    (n, payload)
                    for n, (op, _, payload) in enumerate(calls, 1)
                    if op == "POST" and f"ch_{n}" == checkout_id
                ]
                assert len(pending) == 1
                n, payload = pending[0]
                response.status = options.get("lookup_status", 200)
                data = dict(
                    id=f"ch_{n}",
                    product=payload["product_id"],
                    request_id=payload["request_id"],
                    status="pending",
                    mode="prod" if options.get("live") else "test",
                    units=1,
                    checkout_url=f"https://checkout.creem.io/ch_{n}",
                ) | options.get("lookup", {})
            elif method == "GET":
                product = path.removeprefix("/v1/products/")
                pack = next(p for p in PACKS if "prod_" + p["id"] == product)
                data = (
                    dict(
                        id=product,
                        price=pack["price_cents"],
                        currency="USD",
                        mode="prod" if options.get("live") else "test",
                        status="active",
                        billing_type="onetime",
                        tax_mode="exclusive",
                    )
                    | options["product"]
                )
            else:
                assert (method, path) == ("POST", "/v1/checkouts")
                response.status = 201
                ref = calls[-1][2]
                n = len(calls)
                data = (
                    dict(
                        id=f"ch_{n}",
                        product=ref["product_id"],
                        request_id=ref["request_id"],
                        status="pending",
                        mode="prod" if options.get("live") else "test",
                        units=1,
                        checkout_url=f"https://checkout.creem.io/ch_{n}",
                    )
                    | options["checkout"]
                )
                if options.get("minimal"):
                    data = dict(
                        id=data["id"],
                        status=data["status"],
                        checkout_url=data["checkout_url"],
                        product_id=ref["product_id"],
                    )
            response.read.return_value = json.dumps(data).encode()

        wire.request.side_effect = request
        return wire

    monkeypatch.setattr(http.client, "HTTPSConnection", connection)
    return client, db, calls, options


def receipt(calls):
    num, data = [(n, data) for n, (op, _, data) in enumerate(calls, 1) if op == "POST"][-1]
    product = data["product_id"]
    cents = next(p["price_cents"] for p in PACKS if "prod_" + p["id"] == product)
    return dict(
        id=f"evt_{num}",
        eventType="checkout.completed",
        object=dict(
            id=f"ch_{num}",
            mode="test",
            request_id=data["request_id"],
            units=1,
            status="completed",
            product=dict(
                id=product,
                mode="test",
                price=cents,
                currency="USD",
                billing_type="onetime",
                tax_mode="exclusive",
            ),
            order=dict(
                id=f"ord_{num}",
                transaction=f"tran_{num}",
                mode="test",
                product=product,
                amount=cents,
                currency="USD",
                status="paid",
                type="onetime",
                sub_total=cents,
                tax_amount=50,
                amount_due=cents + 50,
                amount_paid=cents + 50,
            ),
        ),
    )


def test_owner_and_quote_pinned_across_retries(sandbox):
    client, db, calls, _ = sandbox
    assert client.get(ROOT).json() == dict(
        provider="creem", environment="test", enabled=True, packs=PACKS
    )
    for fields in (
        dict(price_cents=1),
        dict(account_id="other"),
        dict(pack_id="bogus"),
        dict(credits=999),
        dict(request_id="bad"),
        dict(success_url="https://bad.test"),
    ):
        assert client.post(PAY, json=DATA | fields).status_code == 422
    assert client.post(PAY, json=DATA, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert client.post(PAY, json=DATA, headers={"X-Hivelane-Account": "other"}).status_code == 409
    assert calls == []
    first = client.post(PAY, json=DATA)
    assert first.json() == {"checkout_url": "https://checkout.creem.io/ch_2"}
    assert client.post(PAY, json=DATA).json() == first.json()
    assert client.post(PAY, json=DATA | dict(pack_id="starter")).status_code == 409
    assert len(calls) == 2
    req = calls[-1][2]
    assert req["request_id"] != DATA["request_id"]
    assert req == dict(
        product_id="prod_standard",
        request_id=req["request_id"],
        units=1,
        success_url=SITE + ROOT + "/return/" + req["request_id"],
    )
    sign_in(client, "bob")
    assert client.post(PAY, json=DATA).status_code == 409
    assert len(calls) == 2


def test_all_packs_deliver_once_to_original_owner(sandbox):
    client, db, calls, _ = sandbox
    before = client.get(WORK).json()
    owner = before["account_id"]
    balance = before["wallet"]["available"]
    for i, pack in enumerate(PACKS):
        data = dict(pack_id=pack["id"], request_id="new-order-" + str(i))
        assert client.post(PAY, json=data).is_success
        event = receipt(calls)
        assert client.get(WORK).json()["wallet"]["available"] == balance
        assert send(client, event).is_success
        assert send(client, event).is_success
        assert send(client, event | dict(id="evt_other" + str(i))).is_success
        assert client.post(PAY, json=data).status_code == 409
        balance += pack["credits"]
        wallet = client.get(WORK).json()
        assert wallet["wallet"]["available"] == balance
        assert wallet["revision"] == before["revision"] + i + 1
        assert wallet["wallet"]["earned"] == before["wallet"]["earned"]
        assert sum(a["channel"] == "creem" for a in wallet["wallet"]["activity"]) == i + 1
        activity = wallet["wallet"]["activity"][0]
        assert activity["channel"] == "creem"
        assert UUID(activity["id"]).version == 4
        assert activity["id"] == event["object"]["request_id"]
        assert event["id"] not in str(wallet)
        profile = client.get("/api/me", headers={"x-hivelane-actor": "personal"})
        assert profile.json()["available_credits"] == balance
    sign_in(client, "bob")
    assert client.get(WORK).status_code == 409
    del client.headers["X-Hivelane-Account"]
    assert client.get(WORK).json()["wallet"]["available"] == before["wallet"]["available"]
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        assert (
            c.execute(
                """SELECT sum(hundredths) FROM credit_postings
                   WHERE channel='creem' AND account_id=?""",
                (owner,),
            ).fetchone()[0]
            == 97500
        )
        assert turns.summary(c, owner)["available"] == balance


def test_no_credit_for_spoofed_incomplete_or_mismatched_receipts(sandbox):
    client, _, calls, _ = sandbox
    client.post(PAY, json=DATA).raise_for_status()
    event = receipt(calls)
    before = client.get(WORK).json()
    assert send(client, event, key="invalid").status_code == 401
    assert send(client, event, suffix=b" ").status_code == 401
    assert send(client, event | dict(eventType="subscription.paid")).is_success
    for key, candidates in [
        (
            "object",
            [
                dict(request_id="other"),
                dict(mode="prod"),
                dict(status="pending"),
                dict(id="ch_unknown"),
                dict(units=2),
                dict(units=True),
            ],
        ),
        (
            "product",
            [
                dict(id="prod_other"),
                dict(price=10),
                dict(currency="EUR"),
                dict(billing_type="recurring"),
                dict(mode="prod"),
            ],
        ),
        (
            "order",
            [
                dict(product="prod_other"),
                dict(mode="prod"),
                dict(status="pending"),
                dict(currency="EUR"),
                dict(amount=1),
                dict(amount_paid=2499),
                dict(amount_paid=2550.0),
                dict(tax_amount=9),
                dict(type="recurring"),
                dict(transaction=None),
            ],
        ),
    ]:
        for changes in candidates:
            bad = json.loads(json.dumps(event))
            obj = bad["object"]
            (obj if key == "object" else obj[key]).update(changes)
            assert send(client, bad).status_code in (400, 409, 422)
    assert client.get(WORK).json()["wallet"] == before["wallet"]
    assert send(client, event).is_success


def test_duplicate_provider_identifiers_do_not_credit_another_order(sandbox):
    client, _, calls, _ = sandbox
    client.post(PAY, json=DATA).raise_for_status()
    first = receipt(calls)
    send(client, first).raise_for_status()
    client.post(PAY, json=DATA | dict(request_id="different-2")).raise_for_status()
    second = receipt(calls)
    assert send(client, second | dict(id=first["id"])).status_code == 409
    for k in ("id", "transaction"):
        bad = json.loads(json.dumps(second))
        bad["object"]["order"][k] = first["object"]["order"][k]
        assert send(client, bad).status_code == 409
    assert send(client, second).is_success


def test_bad_catalog_and_non_test_redirects_fail_closed(sandbox):
    client, _, calls, options = sandbox
    for n, change in enumerate(
        [dict(price=2499), dict(mode="prod"), dict(billing_type="recurring"), dict(currency="EUR")]
    ):
        options["product"] = change
        assert client.post(PAY, json=DATA | dict(request_id=f"catalog-{n}")).status_code == 502
    assert all(method == "GET" for method, _, _ in calls)
    options["product"] = {}
    for n, change in enumerate(
        [
            dict(checkout_url="https://checkout.creem.io.evil.test/ch_6"),
            dict(checkout_url="https://creem.io/checkout/ch_6"),
            dict(mode="prod"),
            dict(product="prod_wrong"),
        ]
    ):
        options["checkout"] = change
        assert client.post(PAY, json=DATA | dict(request_id=f"redirect-{n}")).status_code == 502


def test_receipt_atomicity_and_parallel_replay(sandbox):
    from hivelane.modules.commerce import topups

    client, db, calls, _ = sandbox
    client.post(PAY, json=DATA).raise_for_status()
    event = receipt(calls)
    before = client.get(WORK).json()
    with db.connect() as c:
        c.execute("""CREATE TRIGGER stop_test_preload BEFORE INSERT ON credit_entries
                      BEGIN SELECT RAISE(ABORT,'Ledger write interrupted'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="interrupted"):
        topups.record(db, event)
    assert client.get(WORK).json() == before
    with db.connect() as c:
        assert c.execute("SELECT paid_at FROM creem_checkouts").fetchone()[0] is None
        c.execute("DROP TRIGGER stop_test_preload")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: topups.record(db, event), range(8)))
    after = client.get(WORK).json()
    assert after["wallet"]["available"] == before["wallet"]["available"] + 275
    assert after["revision"] == before["revision"] + 1
    with db.connect() as c, pytest.raises(sqlite3.IntegrityError, match="Sealed checkout"):
        c.execute("UPDATE creem_checkouts SET credits=900")


def test_switching_off_rejects_even_previously_signed_events(sandbox):
    client, db, calls, _ = sandbox
    client.post(PAY, json=DATA).raise_for_status()
    client.app.state.settings = replace(client.app.state.settings, creem=Creem())
    assert not client.get(ROOT).json()["enabled"]
    assert client.post(PAY, json=DATA).status_code == 503
    assert send(client, receipt(calls)).status_code == 404
    with db.connect() as c:
        assert c.execute("SELECT paid_at FROM creem_checkouts").fetchone()[0] is None


def test_documented_minimal_checkout_and_optional_fields(sandbox):
    client, _, calls, options = sandbox
    options["minimal"] = True
    first = client.post(PAY, json=DATA)
    assert first.json() == {"checkout_url": "https://checkout.creem.io/ch_2"}
    assert send(client, receipt(calls)).is_success
    options["minimal"] = False
    for i, overrides in enumerate(
        [
            dict(product_id="prod_wrong"),
            dict(request_id=None),
            dict(units=True),
            dict(units=2),
            dict(request_id="incorrect"),
            dict(mode=None),
        ]
    ):
        options["checkout"] = overrides
        data = DATA | dict(request_id=f"extra-order-{i}")
        assert client.post(PAY, json=data).status_code == 502
    for i, url in enumerate(
        [
            "https://www.creem.io/test/checkout/ch_16",
            "https://creem.io/test/checkout/prod_standard/ch_18",
            "https://creem.io/test/checkout/prod_standard?checkout_id=ch_20",
        ]
    ):
        options["checkout"] = dict(checkout_url=url)
        data = DATA | dict(request_id=f"store-order-{i}")
        assert client.post(PAY, json=data).json() == dict(checkout_url=url)


LIVE_KEY = "creem_" + "p" * 32
LIVE_SITE = "https://shop.example.org"
LIVE = CONFIG | dict(test_enabled=False, live_enabled=True, checkout_enabled=True, api_key=LIVE_KEY)


def test_live_requires_distinct_credentials_and_explicit_start(tmp_path, monkeypatch):
    from hivelane.config import Settings

    for diff in (
        dict(test_enabled=True),
        dict(api_key=KEY),
        dict(api_key=""),
        dict(live_enabled=False),
    ):
        with pytest.raises(ValueError):
            Creem(**(LIVE | diff))
    for site in (SITE, None, "https://localhost", "http://example.com"):
        with pytest.raises(ValueError):
            Settings(data_dir=tmp_path, site_origin=site, creem=Creem(**LIVE))
    for key, value in dict(
        API_KEY=LIVE_KEY,
        WEBHOOK_SECRET=SECRET,
        LIVE_ENABLED="1",
        STARTER_PRODUCT_ID="prod_starter",
        STANDARD_PRODUCT_ID="prod_standard",
        PLUS_PRODUCT_ID="prod_plus",
    ).items():
        monkeypatch.setenv("HIVELANE_CREEM_" + key, value)
    assert not Creem.from_environment().enabled
    monkeypatch.setenv("HIVELANE_CREEM_CHECKOUT_ENABLED", "1")
    assert Creem.from_environment() == Creem(**LIVE)
    assert LIVE_KEY not in repr(Creem.from_environment())
    monkeypatch.setenv("HIVELANE_CREEM_TEST_ENABLED", "1")
    with pytest.raises(ValueError):
        Creem.from_environment()


def live_order(calls):
    event = receipt(calls)
    obj = event["object"]
    for row in (obj, obj["order"], obj["product"]):
        row["mode"] = "prod"
    return event


def reversal(event):
    order = event["object"]["order"]
    return dict(
        id="evt_reverse" + order["id"],
        eventType="refund.created",
        object=dict(
            id="ref_" + order["id"],
            object="refund",
            status="succeeded",
            refund_amount=order["amount_paid"],
            refund_currency="USD",
            transaction=dict(
                mode="prod",
                id=order["transaction"],
                order=order["id"],
                currency="USD",
                amount_paid=order["amount_paid"],
            ),
        ),
    )


def enable_live(sandbox):
    client, _, _, options = sandbox
    options["live"] = True
    client.app.state.settings = replace(
        client.app.state.settings, creem=Creem(**LIVE), site_origin=LIVE_SITE
    )
    return client


def test_live_checkout_return_and_refunds_all_packs(sandbox):
    _, _, calls, options = sandbox
    client = enable_live(sandbox)
    assert client.get(ROOT).json() == dict(
        enabled=True, environment="live", provider="creem", packs=PACKS
    )
    balance = client.get(WORK).json()["wallet"]["available"]
    assert client.post(PAY, json=DATA).status_code == 409
    assert not calls
    for n, pack in enumerate(PACKS):
        url = f"https://www.creem.io/checkout/prod_{pack['id']}/ch_{2 * n + 2}"
        options["checkout"] = dict(checkout_url=url)
        request = dict(pack_id=pack["id"], request_id=f"live-key-{n}", environment="live")
        assert client.post(PAY, json=request).json() == {"checkout_url": url}
        event = live_order(calls)
        ref = event["object"]["request_id"]
        path = ROOT + "/return/" + ref
        assert calls[-1][2]["success_url"] == LIVE_SITE + path
        r = client.get(path + "?signature=not-paid&customer_id=private", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/app#credits/return/" + ref
        assert r.headers["referrer-policy"] == "no-referrer"
        assert client.get(WORK).json()["wallet"]["available"] == balance
        assert send(client, receipt(calls)).status_code == 400
        assert send(client, event).is_success
        assert send(client, event).is_success
        wallet = client.get(WORK).json()["wallet"]
        assert wallet["available"] == balance + pack["credits"]
        assert wallet["activity"][0]["environment"] == "live"
        refund = reversal(event)
        assert send(client, refund, key="incorrect").status_code == 401
        assert send(client, refund).is_success
        assert send(client, refund).is_success
        assert send(client, event).is_success
        wallet = client.get(WORK).json()["wallet"]
        assert wallet["available"] == balance
        assert wallet["activity"][0]["side"] == "refund"
        assert wallet["activity"][0]["checkout_ref"] == ref


def test_paused_still_reconciles_out_of_order_and_partial(sandbox):
    _, _, calls, options = sandbox
    client = enable_live(sandbox)
    data = DATA | dict(environment="live")
    options["checkout"] = dict(checkout_url="https://www.creem.io/test/checkout/ch_2")
    assert client.post(PAY, json=data).status_code == 502
    options["checkout"] = {}
    assert client.post(PAY, json=data).status_code == 409
    topups.recover_pending(
        sandbox[1], client.app.state.settings.creem, calls[1][2]["request_id"], "ch_2"
    )
    client.post(PAY, json=data).raise_for_status()
    event = live_order(calls)
    client.app.state.settings = replace(
        client.app.state.settings, creem=Creem(**(LIVE | dict(checkout_enabled=False)))
    )
    assert not client.get(ROOT).json()["enabled"]
    assert client.post(PAY, json=data).status_code == 503
    balance = client.get(WORK).json()["wallet"]["available"]
    ref = reversal(event)
    obj = ref["object"]
    for mutation in [
        dict(status="pending"),
        dict(refund_amount=True),
        dict(refund_currency="EUR"),
        dict(transaction=obj["transaction"] | dict(mode="test")),
    ]:
        assert send(client, ref | dict(object=obj | mutation)).status_code == 400
    obj["refund_amount"] = 1275
    assert send(client, ref).is_success
    assert client.get(WORK).json()["wallet"]["available"] == balance
    assert send(client, event).is_success
    assert client.get(WORK).json()["wallet"]["available"] == balance + 137.5
    ref.update(id="evt_other")
    obj["id"] = "ref_other"
    assert send(client, ref).is_success
    assert client.get(WORK).json()["wallet"]["available"] == balance
