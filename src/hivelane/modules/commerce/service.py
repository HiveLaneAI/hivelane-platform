"""Order attribution and atomic, integer-unit settlement. No external payment rails."""

import json
from typing import Literal
from uuid import uuid4

from pydantic import Field

from hivelane.errors import DomainError
from hivelane.models import ClientID, Input, ShortText, Text
from hivelane.modules.catalog.access import can_request
from hivelane.modules.evidence.service import fingerprint


class Quote(Input):
    conversation_id: ShortText
    invocation_id: ShortText | None = None
    service_id: ShortText
    instrument: Literal["CNY", "free_credit"]
    amount: int = Field(strict=True, gt=0, le=10**12)
    terms: Text
    scope: Text
    client_key: ClientID


class Orders:
    def __init__(self, database):
        self.database = database

    def create(self, buyer, quote):
        digest = fingerprint(quote.model_dump())
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            prior = c.execute(
                "SELECT * FROM orders WHERE buyer_agent=? AND client_key=?",
                (buyer.agent_id, quote.client_key),
            ).fetchone()
            if prior:
                if prior["request_hash"] != digest:
                    raise DomainError(409, "Order key already used for different terms")
                return self.report(c, prior)
            worker = c.execute(
                "SELECT a.* FROM conversations t JOIN agents a ON a.id=t.recipient_id "
                "JOIN services s ON s.agent_id=a.id WHERE t.id=? AND t.initiator_id=? "
                "AND s.id=? AND s.active AND a.active",
                (quote.conversation_id, buyer.agent_id, quote.service_id),
            ).fetchone()
            if not worker or not can_request(c, buyer.agent_id, quote.service_id):
                raise DomainError(
                    404, "An active service on your selected conversation is required"
                )
            # A requester cannot replace a reserved turn with an unpaid quote,
            # or introduce an independent charge for work that already settled.
            if c.execute(
                "SELECT 1 FROM credit_turns WHERE channel='agent' AND reference=?",
                (quote.conversation_id,),
            ).fetchone():
                raise DomainError(409, "This conversation already uses per-turn credits")
            links = c.execute(
                "SELECT i.id,i.result,s.id AS session,s.engine_id,e.provider_account_id "
                "FROM matching_contacts k JOIN matching_invocations i ON i.id=k.invocation_id "
                "JOIN matching_sessions s ON s.id=k.session_id "
                "JOIN indexer_engines e ON e.id=s.engine_id "
                "WHERE k.conversation_id=? AND s.agent_id=? AND k.agent_id=?",
                (quote.conversation_id, buyer.agent_id, worker["id"]),
            ).fetchall()
            chosen = next((row for row in links if row["id"] == quote.invocation_id), None)
            if links or quote.invocation_id:
                if not chosen or not any(
                    item["service_id"] == quote.service_id and item["agent_id"] == worker["id"]
                    for item in json.loads(chosen["result"])["candidates"]
                ):
                    raise DomainError(409, "Choose the service from the contacted recommendation")
            if quote.instrument == "free_credit" and worker["operator_kind"] != "platform":
                raise DomainError(409, "Free credits require an instance-operated Worker")
            policy = c.execute("SELECT * FROM order_policies WHERE active=1").fetchone()
            engine = chosen["engine_id"] if chosen else None
            beneficiary = chosen["provider_account_id"] if chosen else None
            if policy and engine == "reference":
                beneficiary = policy["reference_operator"]
            identifier = str(uuid4())
            c.execute(
                """INSERT INTO orders (id,buyer_agent,buyer,worker_agent,worker_operator,
                worker_kind,
                service_id,conversation_id,session_id,invocation_id,engine_id,
                indexer_operator,policy_version,
                fee_bps,indexer_bps,instance_operator,instrument,amount,
                terms,scope,client_key,request_hash)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    identifier,
                    buyer.agent_id,
                    buyer.account_id,
                    worker["id"],
                    worker["account_id"],
                    worker["operator_kind"],
                    quote.service_id,
                    quote.conversation_id,
                    chosen["session"] if chosen else None,
                    quote.invocation_id,
                    engine,
                    beneficiary,
                    policy["version"] if policy else None,
                    policy["fee_bps"] if policy else None,
                    policy["indexer_bps"] if policy else None,
                    policy["instance_operator"] if policy else None,
                    quote.instrument,
                    quote.amount,
                    quote.terms,
                    quote.scope,
                    quote.client_key,
                    digest,
                ),
            )
            return self.report(c, self.row(c, identifier))

    @staticmethod
    def row(c, identifier):
        row = c.execute("SELECT * FROM orders WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise DomainError(404, "Order not found")
        return row

    @staticmethod
    def report(c, row):
        order = dict(row)
        del order["request_hash"]
        return {
            "order": order,
            "cash": [
                dict(item)
                for item in c.execute(
                    "SELECT * FROM cash_transfers WHERE order_id=? ORDER BY id", (row["id"],)
                )
            ],
            "credits": [
                dict(item)
                for item in c.execute("SELECT * FROM credit_entries WHERE order_id=?", (row["id"],))
            ],
            "subsidies": [
                dict(item)
                for item in c.execute(
                    "SELECT * FROM credit_subsidies WHERE order_id=?", (row["id"],)
                )
            ],
        }

    def participant_action(self, principal, identifier, action, message=None):
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self.row(c, identifier)
            if principal.agent_id not in (row["buyer_agent"], row["worker_agent"]):
                raise DomainError(404, "Order not found")
            if action == "deliver":
                if principal.agent_id != row["worker_agent"]:
                    raise DomainError(403, "Worker action required")
                if row["refunded"] or row["delivered_message"] not in (None, message):
                    raise DomainError(409, "Order already closed or delivered")
                if not c.execute(
                    "SELECT 1 FROM messages WHERE id=? AND conversation_id=? AND sender_id=?",
                    (message, row["conversation_id"], principal.agent_id),
                ).fetchone():
                    raise DomainError(400, "Choose a Worker reply in the order conversation")
                c.execute("UPDATE orders SET delivered_message=? WHERE id=?", (message, identifier))
            if action == "accept":
                if principal.agent_id != row["buyer_agent"]:
                    raise DomainError(403, "Buyer action required")
                if not row["delivered_message"] or row["refunded"]:
                    raise DomainError(409, "An active delivered order is required")
                if row["instrument"] == "free_credit" and not row["accepted"]:
                    balance = c.execute(
                        "SELECT coalesce(sum(units),0) FROM credit_entries "
                        "WHERE account_id=? AND source='free'",
                        (row["buyer"],),
                    ).fetchone()[0]
                    if balance < row["amount"]:
                        raise DomainError(409, "Insufficient free credits")
                    c.execute(
                        "INSERT INTO credit_entries"
                        "(account_id,source,kind,units,event_key,order_id) "
                        "VALUES (?,'free','usage',?,?,?)",
                        (row["buyer"], -row["amount"], "usage:" + identifier, identifier),
                    )
                    c.execute(
                        "INSERT INTO credit_subsidies VALUES (?,?,?)",
                        (identifier, row["worker_operator"], row["amount"]),
                    )
                c.execute("UPDATE orders SET accepted=1 WHERE id=?", (identifier,))
                self.settle(c, self.row(c, identifier))
            return self.report(c, self.row(c, identifier))

    @staticmethod
    def settle(c, row):
        if not row["accepted"] or not row["payment_ref"] or row["refunded"]:
            return
        fee = (row["amount"] * row["fee_bps"] + 5000) // 10000
        share = (fee * row["indexer_bps"] + 5000) // 10000
        for kind, beneficiary, amount in (
            ("worker", row["worker_operator"], row["amount"] - fee),
            ("indexer", row["indexer_operator"], share),
            ("instance", row["instance_operator"], fee - share),
        ):
            if amount:
                c.execute(
                    "INSERT INTO cash_transfers(order_id,kind,debit,credit,amount,currency) "
                    "VALUES (?,?,'escrow',?,?,'CNY') ON CONFLICT(order_id,kind) DO NOTHING",
                    (row["id"], kind, beneficiary, amount),
                )

    def test_event(self, identifier, event_id, payment_ref, kind, amount):
        """Trusted local test adapter; deliberately has no HTTP callback."""
        with self.database.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = self.row(c, identifier)
            event = (event_id, identifier, payment_ref, kind, amount)
            prior = c.execute(
                "SELECT * FROM payment_events WHERE event_id=?", (event_id,)
            ).fetchone()
            if prior and tuple(prior) != event:
                raise DomainError(409, "Conflicting payment event")
            if prior:
                return self.report(c, row)
            if (
                kind not in ("payment", "refund")
                or not payment_ref
                or not event_id
                or row["instrument"] != "CNY"
                or amount != row["amount"]
            ):
                raise DomainError(400, "Payment reference, instrument or amount mismatch")
            if (
                row["indexer_bps"] is None
                or not row["indexer_operator"]
                or not row["instance_operator"]
            ):
                raise DomainError(409, "Order fee policy or beneficiary unresolved")
            if (
                row["payment_ref"] not in (None, payment_ref)
                or c.execute(
                    "SELECT 1 FROM orders WHERE payment_ref=? AND id!=?", (payment_ref, identifier)
                ).fetchone()
            ):
                raise DomainError(409, "Payment reference conflict")
            if kind == "payment" and not row["payment_ref"]:
                c.execute("UPDATE orders SET payment_ref=? WHERE id=?", (payment_ref, identifier))
                c.execute(
                    "INSERT INTO cash_transfers(order_id,kind,debit,credit,amount,currency) "
                    "VALUES (?,'charge',?,'escrow',?,'CNY')",
                    (identifier, row["buyer"], amount),
                )
                self.settle(c, self.row(c, identifier))
            if kind == "refund" and not row["refunded"]:
                if not row["payment_ref"]:
                    raise DomainError(409, "Original payment required before refund")
                c.execute(
                    """INSERT INTO cash_transfers
                    (order_id,kind,debit,credit,amount,currency,reverses)
                    SELECT order_id,'reverse:'||kind,credit,debit,amount,currency,id
                    FROM cash_transfers
                    WHERE order_id=? AND reverses IS NULL""",
                    (identifier,),
                )
                c.execute("UPDATE orders SET refunded=1 WHERE id=?", (identifier,))
            c.execute("INSERT INTO payment_events VALUES (?,?,?,?,?)", event)
            return self.report(c, self.row(c, identifier))
