"""Independent stdlib-only Indexer implementation. No platform-internal imports."""

import argparse
import hmac
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def match(payload):
    if payload.get("protocol") != "hivelane.indexer.v1":
        raise ValueError("Unsupported protocol")
    query = " ".join([payload["original_query"], *payload["turns"]]).casefold()
    if query == "help":
        return {
            "protocol": "hivelane.indexer.v1",
            "outcome": "clarification",
            "question": "Which service do you need?",
            "candidates": [],
        }
    words = set(re.findall(r"[a-z0-9]+", query))
    limit = payload.get("constraints", {}).get("response_seconds")
    choices = []
    for service in payload["data"]["services"]:
        response = service.get("response_seconds")
        if limit and (response is None or response > limit):
            continue
        text = " ".join([service["name"], service["description"], *service["tags"]]).casefold()
        hits = sorted(word for word in words if word in text)
        if hits:
            choices.append(
                {
                    "agent_id": service["agent_id"],
                    "service_id": service["id"],
                    "score": len(hits),
                    "reasons": ["Matching words: " + ", ".join(hits)],
                }
            )
    choices.sort(key=lambda c: (-c["score"], c["agent_id"], c["service_id"]))
    unique = []
    seen = set()
    for candidate in choices:
        if candidate["agent_id"] not in seen:
            unique.append(candidate)
            seen.add(candidate["agent_id"])
    return {
        "protocol": "hivelane.indexer.v1",
        "outcome": "recommendations" if unique else "no_match",
        "candidates": unique[:3],
        "suggested_question": "Can you help with this request and its response deadline?",
    }


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        token = os.environ.get("INDEXER_BEARER_TOKEN")
        if self.path != "/match":
            self.send_error(404)
            return
        if token and not hmac.compare_digest(
            self.headers.get("Authorization", ""), "Bearer " + token
        ):
            self.send_error(401)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1048576:
                raise ValueError()
            result = match(json.loads(self.rfile.read(length)))
            body = json.dumps(result).encode()
        except (ValueError, KeyError, TypeError):
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8831)
    args = parser.parse_args()
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
