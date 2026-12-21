"""A member can spend preloaded credits, but only an administrator can add them."""

from dataclasses import replace

import pytest
from test_account_settings import sign_in

from hivelane.modules.commerce import turns

ADMIN = "/api/admin/credits"
TOPUP = ADMIN + "/deposits"
WORK = "/api/v1/hosted/workspace"


@pytest.fixture
def operator(pilot):
    web, users, db = pilot
    app = web.app
    app.state.settings = replace(app.state.settings, admin_users=("alice",))
    sign_in(web)
    operator_id = web.get("/api/me").json()["account_id"]
    data = dict(operator_id=operator_id, username="bob", credits=3, reference="demo-123")
    return web, users, db, data


def test_deposit_scope_and_validation(operator):
    web, users, _, data = operator
    for kind in ("owner", "agent"):
        assert web.post(TOPUP, headers=users["alice"][kind], json=data).status_code == 403
    for amount in (True, 0, -1, 0.5, 10001, "5"):
        assert web.post(TOPUP, json=data | {"credits": amount}).status_code == 422
    assert web.post(TOPUP, json=data | {"operator_id": "someone-else"}).status_code == 409
    assert web.post(TOPUP, json=data | {"username": "unknown"}).status_code == 404
    assert web.post(TOPUP, json=data | {"reference": " "}).status_code == 422
    sign_in(web, "bob")
    assert web.post(TOPUP, json=data).status_code == 403
    assert "deposits" not in web.get("/api/v1/credits/policy").json()


def test_deposit_is_once_spendable_and_not_income(operator):
    web, users, db, data = operator
    owner = data["operator_id"]
    sign_in(web, "bob")
    before = web.get(WORK).json()
    bob = before["account_id"]
    sign_in(web)
    first = web.post(TOPUP, json=data)
    first.raise_for_status()
    assert web.post(TOPUP, json=data).json() == first.json()
    assert web.post(TOPUP, json=data | {"credits": 2}).status_code == 409
    assert web.post(TOPUP, json=data | {"username": "alice"}).status_code == 409
    history = web.get(ADMIN).json()
    assert history["operator_id"] == owner
    assert [row["reference"] for row in history["deposits"]] == ["demo-123"]
    assert "available_credits" not in web.get("/api/me", headers=users["bob"]["agent"]).json()
    sign_in(web, "bob")
    wallet = web.get(WORK).json()
    assert wallet["revision"] > before["revision"]
    assert wallet["wallet"]["earned"] == before["wallet"]["earned"]
    deposit = wallet["wallet"]["activity"][0]
    assert deposit["channel"] == "preload" and deposit["amount"] == 3
    assert "demo-123" not in str(deposit)
    available = before["wallet"]["available"] + 3
    assert wallet["wallet"]["available"] == available
    assert (
        web.get("/api/me", headers={"x-hivelane-actor": "personal"}).json()["available_credits"]
        == available
    )
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        assert (
            c.execute(
                "SELECT sum(hundredths) FROM credit_postings WHERE kind='preload' AND account_id=?",
                (bob,),
            ).fetchone()[0]
            == 300
        )
        for n in range(available):
            key = f"agent:preload{n}"
            assert turns.reserve(c, key, bob, owner, "agent", "thread", "Demo")
            assert turns.settle(c, key)
        assert turns.summary(c, bob)["available"] == 0
        assert turns.summary(c, owner)["earned"] == available
    assert web.get(WORK).json()["wallet"]["spent"] == available
