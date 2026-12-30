"""Canonical Hivelane reference ranking and indexer.v1 recommendation implementation."""

import re


def query_tokens(query: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9_+-]+|[\u3400-\u9fff]+", query.casefold()))
    for token in tuple(tokens):
        if re.fullmatch(r"[\u3400-\u9fff]{3,}", token):
            tokens.update(token[index : index + 2] for index in range(len(token) - 1))
    return tokens


def rank_profiles(query: str, cards: list[dict], limit: int | None = 3) -> list[dict]:
    tokens = query_tokens(query)
    candidates = []
    for card in cards:
        tags = [
            tag
            for tag in card["tags"]
            if tag.casefold() in query.casefold()
            or any(token in tag.casefold() for token in tokens)
        ]
        expertise_hits = sorted(token for token in tokens if token in card["expertise"].casefold())
        name_hits = sorted(token for token in tokens if token in card["name"].casefold())
        score = len(tags) * 6 + len(expertise_hits) * 2 + len(name_hits)
        if score:
            reasons = []
            if tags:
                reasons.append({"field": "tags", "matches": tags})
            if expertise_hits:
                reasons.append({"field": "expertise", "matches": expertise_hits[:8]})
            if name_hits:
                reasons.append({"field": "name", "matches": name_hits[:8]})
            candidates.append({**card, "match_score": score, "reasons": reasons})
    candidates.sort(key=lambda item: (-item["match_score"], item["name"], item["id"]))
    candidates = candidates[:limit]
    return candidates


def match(request: dict, known_agents: set[str] | None = None) -> dict:
    query = " ".join([request["original_query"], *request["turns"]])
    # A full Chinese brief can be a single whitespace-delimited word. Reuse the
    # ranker's Han tokens without changing the original text sent to the specialist.
    if (
        not request["turns"]
        and len(query.split()) < 2
        and not any(ch.isdigit() for ch in query)
        and not (re.search(r"[\u3400-\u9fff]", query) and len(query_tokens(query)) > 1)
    ):
        return dict(
            protocol="hivelane.indexer.v1",
            outcome="clarification",
            candidates=[],
            question="What specific service or outcome do you need?",
        )
    profiles = {item["id"]: item for item in request["data"]["agents"]}
    services = {item["id"]: item for item in request["data"]["services"]}
    cards = []
    for item in services.values():
        if item["agent_id"] not in profiles:
            continue
        deadline = request.get("constraints", {}).get("response_seconds")
        if deadline and (item["response_seconds"] is None or item["response_seconds"] > deadline):
            continue
        cards.append(
            {
                "id": item["id"],
                "name": item["name"],
                "expertise": item["description"],
                "tags": item["tags"],
                "sources": [],
            }
        )
    candidates = []
    used = set()
    ranked = rank_profiles(query, cards, limit=None)
    if known_agents:
        ranked.sort(
            key=lambda item: (
                item["match_score"],
                services[item["id"]]["agent_id"] in known_agents,
            ),
            reverse=True,
        )
    for item in ranked:
        service = services[item["id"]]
        if service["agent_id"] in used:
            continue
        used.add(service["agent_id"])
        reasons = [
            f"{reason['field']}: {', '.join(reason['matches'])}"[:200].rstrip()
            for reason in item["reasons"]
        ]
        if request.get("constraints", {}).get("response_seconds"):
            reasons.append(f"Declared response window: {service['response_seconds']} seconds")
        if known_agents and service["agent_id"] in known_agents:
            reasons.append("You allow this contact to be used for matching")
        candidates.append(
            dict(
                agent_id=service["agent_id"],
                service_id=service["id"],
                score=item["match_score"],
                reasons=reasons,
            )
        )
    candidates = candidates[:3]
    question = (
        f"My request is: {request['original_query']}. "
        "Can you help, within what time, and with what limitations?"
    )
    return dict(
        protocol="hivelane.indexer.v1",
        outcome="recommendations" if candidates else "no_match",
        candidates=candidates,
        suggested_question=question if len(question) <= 4000 else request["original_query"],
    )
