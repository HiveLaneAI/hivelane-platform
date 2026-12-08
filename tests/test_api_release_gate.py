"""A release requires executed, passing assertions for every approved journey."""

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("mode", ["pass", "assertion", "skip", "xfail", "missing", "deselect"])
def test_gate_requires_every_assertion(tmp_path, mode):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    gate = scripts / "api_acceptance.py"
    shutil.copyfile(ROOT / "scripts/api_acceptance.py", gate)
    cases = tomllib.loads((ROOT / "scripts/api-acceptance.toml").read_text())
    manifest = []
    for key in cases:
        test = "test_missing" if mode == "missing" and key == "A1" else "test_contract"
        manifest.append(f'[{key}]\nname="{key}"\ntests=["fixture::{test}"]')
    (scripts / "api-acceptance.toml").write_text("\n".join(manifest))
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_fixture.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('case',['first','second'])\n"
        "def test_contract(case):\n"
        "    if case == 'second':\n        "
        + {
            "assertion": "assert False",
            "skip": "pytest.skip('fixture')",
            "xfail": "pytest.xfail('fixture')",
        }.get(mode, "pass")
        + "\n"
    )
    env = {
        **os.environ,
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTEST_ADDOPTS": "-k first" if mode == "deselect" else "",
    }
    result = subprocess.run([sys.executable, "-I", gate], env=env, capture_output=True, text=True)
    assert (result.returncode == 0) == (mode == "pass"), result.stdout + result.stderr
