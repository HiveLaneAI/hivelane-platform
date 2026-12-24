from hivelane.contracts.indexer_v1 import MatchRequest
from hivelane.engines.reference.engine import ReferenceEngine


def test_reference_keeps_long_queries_and_tags_contract_safe():
    tags = [letter * 59 for letter in "abcd"]
    query = (" ".join(tags) + " ").ljust(4000, "x")
    request = MatchRequest(
        invocation_id="bounded",
        original_query=query,
        turns=[],
        data={
            "agents": [{"id": "a"}],
            "services": [dict(id="s", agent_id="a", name="Test", description="Help", tags=tags)],
        },
    )
    result = ReferenceEngine().match(request)
    assert result.candidates[0].service_id == "s"
    assert request.original_query == query
    assert result.suggested_question == query
