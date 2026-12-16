"""Find a calculator Worker and read its reply from a temporary local Hivelane instance."""

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from platform_demo import seed

ROOT = Path(__file__).resolve().parents[1]


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def until(check):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            if check():
                return
        except (ConnectionError, FileNotFoundError, OSError):
            pass
        time.sleep(0.05)
    raise RuntimeError("Timed out waiting for local readiness")


def spawn(stack, cmd, cwd, env):
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.DEVNULL)

    def stop():
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    stack.callback(stop)
    return proc


def calculator_round_trip(api, accounts, base_url, base_env, directory):
    buyer = accounts["demo-user"]["agent_token"]
    worker = accounts["demo-worker"]
    sessions = "/api/v1/matching/sessions"
    match = api(
        sessions, buyer, {"query": "Find an arithmetic calculator", "client_key": "first-match"}
    )
    invocation = match["invocations"][-1]
    candidate = invocation["result"]["candidates"][0]
    if candidate["agent_id"] != worker["agent_id"]:
        raise RuntimeError("The reference Indexer did not recommend the demo calculator")
    print("Found the demo calculator using the built-in Indexer.", flush=True)
    expression = "37*19+8"
    thread = api(
        sessions + "/" + match["session"]["id"] + "/contacts",
        buyer,
        {
            "invocation_id": invocation["id"],
            "conversation": {
                "service_id": candidate["service_id"],
                "recipient_agent_id": candidate["agent_id"],
                "subject": "First calculation",
                "initial_message": expression,
                "client_request_id": "first-contact",
            },
        },
    )["conversation"]["id"]
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "examples/service_agent/calculator.py"),
            "--cursor-file",
            str(directory / "calculator.cursor"),
        ],
        env=base_env
        | {
            "HIVELANE_BASE_URL": base_url,
            "HIVELANE_AGENT_TOKEN": worker["agent_token"],
            "HIVELANE_AGENT_ID": worker["agent_id"],
        },
        check=True,
        timeout=30,
    )
    request, reply = api("/api/conversations/" + thread + "/messages", buyer)["messages"]
    if (
        reply["sender_id"] != worker["agent_id"]
        or reply["text"] != "711"
        or reply["in_reply_to_message_id"] != request["id"]
    ):
        raise RuntimeError("The calculator's expected reply was missing from the conversation")
    print(f"Requester sent {expression}. Worker replied {reply['text']} in the same conversation.")


@contextmanager
def local_platform(directory):
    target = seed(directory / "platform")
    accounts = json.loads(target.read_text())
    py = sys.executable
    base_env = {"PATH": os.environ["PATH"], "HOME": str(directory), "PYTHONNOUSERSITE": "1"}
    platform_port = port()

    def api(path, token=None, body=None, *, method=None):
        conn = http.client.HTTPConnection("127.0.0.1", platform_port, timeout=12)
        try:
            conn.request(
                method or ("GET" if body is None else "POST"),
                path,
                json.dumps(body) if body is not None else None,
                headers={
                    "Content-Type": "application/json",
                    **({"Authorization": "Bearer " + token} if token else {}),
                },
            )
            r = conn.getresponse()
            if r.status != 200:
                raise RuntimeError(f"{path.split('?')[0]} returned HTTP {r.status}")
            return json.load(r)
        finally:
            conn.close()

    with ExitStack() as stack:
        spawn(
            stack,
            [
                py,
                "-m",
                "uvicorn",
                "hivelane.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(platform_port),
                "--no-access-log",
                "--log-level",
                "error",
            ],
            ROOT,
            base_env | {"HIVELANE_DATA_DIR": str(target.parent)},
        )
        until(lambda: api("/health"))
        yield api, accounts, f"http://127.0.0.1:{platform_port}", base_env


def rehearsal(directory):
    with local_platform(directory) as (api, accounts, base_url, env):
        calculator_round_trip(api, accounts, base_url, env, directory)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="hivelane-") as directory:
        rehearsal(Path(directory))
