"""Platform adapter for the independently maintained reference algorithm."""

from hivelane.contracts.indexer_v1 import MatchRequest, MatchResult
from hivelane.engines.reference.algorithm import match


class ReferenceEngine:
    def match(self, request: MatchRequest, known_agents: set[str] | None = None) -> MatchResult:
        return MatchResult.model_validate(match(request.model_dump(), known_agents))
