"""Shared task inputs with narrow forms for delegated buyer operations."""

from typing import Literal

from pydantic import Field

from hivelane.models import ClientID, Input, Text


class Brief(Input):
    quote: ClientID
    service_id: ClientID
    price: int = Field(strict=True, ge=1, le=999)
    body: Text
    client_key: ClientID


class Action(Input):
    version: int = Field(strict=True, ge=1)
    action: Literal["approve", "decline", "cancel", "accept", "reply", "revise"]
    body: Text | None = None
    client_key: ClientID


class Message(Action):
    action: Literal["reply", "revise"]
    body: Text


class Finish(Action):
    action: Literal["accept", "cancel"]
    body: None = None
