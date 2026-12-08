"""Build a wheel and release it only after its installed code passes API acceptance."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build(destination):
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        work = Path(tmp)
        staged = work / "candidate"
        env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(work / "venv")}
        subprocess.run(["uv", "build", "--wheel", "--out-dir", staged], cwd=ROOT, check=True)
        (wheel,) = staged.glob("*.whl")
        subprocess.run(
            ["uv", "sync", "--locked", "--extra", "mcp", "--group", "dev", "--no-install-project"],
            cwd=ROOT,
            env=env,
            check=True,
        )
        python = work / "venv/bin/python"
        subprocess.run(["uv", "pip", "install", "--python", python, "--no-deps", wheel], check=True)
        subprocess.run(
            [
                python,
                "-I",
                ROOT / "scripts/api_acceptance.py",
                "--junitxml",
                staged / "api-acceptance.xml",
            ],
            cwd=work,
            env=env,
            check=True,
        )
        staged.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    build(parser.parse_args().destination)
