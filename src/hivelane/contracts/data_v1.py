from typing import Literal

from pydantic import Field

from hivelane.models import ClientID, Input, ShortText, Tag, Text


class AgentCreate(Input):
    name: ShortText
    organization_id: str | None = None


class ServiceOffering(Input):
    name: ShortText
    description: Text
    tags: list[Tag] = Field(default_factory=list, max_length=20)
    response_seconds: int | None = Field(default=None, ge=1, le=2592000)
    active: bool = True
    audience: Literal["everyone", "friends", "extended"] = "everyone"
    acceptance: Literal["auto", "manual"] = "auto"
    concurrent: int | None = Field(default=None, strict=True, ge=1, le=1000)
    daily: int | None = Field(default=None, strict=True, ge=1, le=1000)


class SourceConnection(Input):
    provider: Tag
    namespace: ShortText
    agent_id: str | None = None


class Relation(Input):
    target_external_id: ShortText
    label: Tag


class SourceRecord(Input):
    source_id: ShortText
    version: ShortText
    external_id: ShortText
    claims: dict[Tag, Text] = Field(default_factory=dict, max_length=30)
    relations: list[Relation] = Field(default_factory=list, max_length=50)
    observed_at: float = Field(ge=0, allow_inf_nan=False)
    deleted: bool = False


class SyncBatch(Input):
    client_key: ClientID
    expected_cursor: str | None = Field(default=None, max_length=200)
    next_cursor: str | None = Field(default=None, max_length=200)
    records: list[SourceRecord] = Field(max_length=50)


class DataGrant(Input):
    connection_id: str
    engine_id: str
    fields: list[
        Literal[
            "claims",
            "relations",
            "external_identity",
            "claims.contributed_repositories",
            "claims.window_start",
            "claims.window_end",
        ]
    ] = Field(min_length=1, max_length=6)
    purpose: Literal["matching"] = "matching"


class Evaluation(Input):
    kind: Literal["service", "routing", "evaluation_system"]
    subject_id: ShortText
    value: dict = Field(max_length=20)
