"""A narrowly scoped service runtime, separate from the API process."""

import argparse
import ast
import math
import operator
import os
from pathlib import Path

from hivelane.adapters.client import AgentClient

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def calculate(text):
    if len(text) > 200:
        return "Unsupported: send an arithmetic expression using +, -, *, or /."
    try:
        tree = ast.parse(text.strip(), mode="eval")
        if len(list(ast.walk(tree))) > 50:
            raise ValueError()

        def evaluate(node):
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                value = node.value
            elif isinstance(node, ast.BinOp) and type(node.op) in OPS:
                value = OPS[type(node.op)](evaluate(node.left), evaluate(node.right))
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                value = evaluate(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
            else:
                raise ValueError()
            if not math.isfinite(value) or abs(value) > 10**12:
                raise ValueError()
            return value

        value = evaluate(tree.body)
        return str(int(value)) if value == int(value) else str(value)
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError):
        return "Unsupported: send an arithmetic expression using +, -, *, or /."


def run_once(client, cursor=0):
    client.verify_identity()
    page = client.call("/api/agent/inbox?after=" + str(cursor) + "&limit=100")
    processed = 0
    for message in page["messages"]:
        if message["requires_response"] and message["delivery_status"] != "replied":
            result = client.call(
                "/api/agent/replies",
                "POST",
                {"request_id": message["request_id"], "result": calculate(message["text"])},
            )
            if not result.get("received"):
                raise RuntimeError("Reply was not acknowledged")
            processed += 1
        cursor = message["id"]
    return cursor, processed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cursor-file", type=Path, required=True)
    args = parser.parse_args()
    client = AgentClient(
        os.environ["HIVELANE_BASE_URL"],
        os.environ["HIVELANE_AGENT_TOKEN"],
        os.environ["HIVELANE_AGENT_ID"],
    )
    cursor = int(args.cursor_file.read_text()) if args.cursor_file.exists() else 0
    next_cursor, count = run_once(client, cursor)
    args.cursor_file.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.cursor_file.with_suffix(".tmp")
    temporary.write_text(str(next_cursor))
    temporary.replace(args.cursor_file)
    print(f"Processed {count} arithmetic request(s).")


if __name__ == "__main__":
    main()
