from fastapi import APIRouter, Request
from pydantic import Field

from hivelane.api.dependencies import Actor
from hivelane.models import Input
from hivelane.modules.commerce.service import Quote

router = APIRouter(prefix="/v1/orders")


class Delivery(Input):
    message_id: int = Field(gt=0)


@router.post("")
def create_order(data: Quote, value: Actor, request: Request):
    return request.app.state.orders.create(value, data)


@router.get("/{identifier}")
def order(identifier: str, value: Actor, request: Request):
    return request.app.state.orders.participant_action(value, identifier, "read")


@router.post("/{identifier}/delivery")
def deliver(identifier: str, data: Delivery, value: Actor, request: Request):
    return request.app.state.orders.participant_action(
        value, identifier, "deliver", data.message_id
    )


@router.post("/{identifier}/accept")
def accept(identifier: str, value: Actor, request: Request):
    return request.app.state.orders.participant_action(value, identifier, "accept")
