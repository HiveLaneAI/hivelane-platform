from typing import Literal

from pydantic import Field, SecretStr, model_validator

from hivelane.models import ClientID, Input, ShortText, Text


class Constraints(Input):
    response_seconds: int | None = Field(default=None, ge=1, le=2592000)


class EngineCreate(Input):
    name: ShortText
    description: Text


class EngineVersion(Input):
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$", max_length=32)
    endpoint: str = Field(max_length=2048)
    token: SecretStr | None = Field(default=None, min_length=16, max_length=512)
    capabilities: list[Literal["clarification", "services", "evidence"]] = Field(
        default_factory=list, max_length=3
    )


class MatchStart(Input):
    query: Text
    engine_id: str = "reference"
    version: str | None = None
    client_key: ClientID
    constraints: Constraints = Field(default_factory=Constraints)
    allow_remote: bool = False


class MatchTurn(Input):
    text: Text
    client_key: ClientID


class Candidate(Input):
    agent_id: ShortText
    service_id: ShortText
    score: float = Field(ge=0, le=1000000, allow_inf_nan=False)
    reasons: list[ShortText] = Field(min_length=1, max_length=10)
    evidence_ids: list[ShortText] = Field(default_factory=list, max_length=20)


class MatchResult(Input):
    protocol: Literal["hivelane.indexer.v1"] = "hivelane.indexer.v1"
    outcome: Literal["clarification", "recommendations", "no_match"]
    question: ShortText | None = None
    candidates: list[Candidate] = Field(default_factory=list, max_length=3)
    suggested_question: Text | None = None

    @model_validator(mode="after")
    def coherent(self):
        if self.outcome == "clarification" and (not self.question or self.candidates):
            raise ValueError("Clarification needs a question and no candidates")
        if self.outcome == "recommendations" and (not self.candidates or self.question):
            raise ValueError("Recommendations need candidates and no clarification")
        if self.outcome == "no_match" and (self.candidates or self.question):
            raise ValueError("No match cannot contain candidates or a question")
        return self


class MatchRequest(Input):
    protocol: Literal["hivelane.indexer.v1"] = "hivelane.indexer.v1"
    invocation_id: ShortText
    original_query: Text
    turns: list[Text] = Field(max_length=20)
    constraints: Constraints = Field(default_factory=Constraints)
    data: dict
