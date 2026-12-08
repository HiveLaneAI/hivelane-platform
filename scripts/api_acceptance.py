"""Run the approved API journeys. Every selected parameter and phase must pass."""

import argparse
import os
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    f"{group}{i}"
    for group, count in zip("ABCDEF", (4, 5, 4, 4, 4, 4), strict=True)
    for i in range(1, count + 1)
}


class Results:
    def __init__(self):
        self.collected = {}
        self.phases = {}
        self.deselected = False

    def pytest_collection_finish(self, session):
        for item in session.items:
            self.collected.setdefault(item.nodeid.split("[", 1)[0], []).append(item.nodeid)

    def pytest_deselected(self, items):
        self.deselected |= bool(items)

    def pytest_runtest_logreport(self, report):
        if report.passed and not hasattr(report, "wasxfail"):
            self.phases.setdefault(report.nodeid, set()).add(report.when)

    def passed(self, selector):
        items = self.collected.get(selector, [])
        return bool(items) and all(
            self.phases.get(item) == {"setup", "call", "teardown"} for item in items
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--junitxml", type=Path)
    args = parser.parse_args()
    report = args.junitxml.resolve() if args.junitxml else None
    cases = tomllib.loads((ROOT / "scripts/api-acceptance.toml").read_text())
    if set(cases) != EXPECTED or any(not c["tests"] for c in cases.values()):
        parser.error("Every approved journey A1 through F4 must declare its assertions")
    selected = {}
    for key, case in cases.items():
        selected[key] = []
        for ref in case["tests"]:
            module, name = ref.split("::")
            selected[key].append(f"tests/test_{module}.py::{name}")
    nodes = sorted({node for group in selected.values() for node in group})
    os.chdir(ROOT)
    results = Results()
    options = ["-q", "--strict-markers", "-o", "addopts="]
    if report:
        options.append(f"--junitxml={report}")
    status = pytest.main([*options, *nodes], plugins=[results])
    passed = 0
    for key, case in cases.items():
        ok = all(results.passed(node) for node in selected[key])
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'} {key}  {case['name']}")
    print(f"API acceptance: {passed}/{len(cases)} journeys passed")
    return int(status) or int(results.deselected or passed != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
