"""Run the opt-in key mount checks against synthetic paths and file metadata."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hivelane import config

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX file metadata")
EVENTS = "HIVELANE_MCP_EVENT_KEY_FILE"
HOSTED = "HIVELANE_HOSTED_KEY_FILE"
FLEET = "HIVELANE_HOSTED_FLEET_KEY_FILE"


def check(tmp_path, files, *args):
    # No ambient credentials or operator configuration reach this subprocess.
    run = subprocess.run(
        [sys.executable, "-B", "-m", "hivelane.config", "check-key-files", *args],
        cwd=tmp_path,
        env={"PYTHONPATH": str(Path(config.__file__).resolve().parents[1]), **files},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert not run.stderr
    assert "private" not in run.stdout and str(tmp_path) not in run.stdout
    return run.returncode, run.stdout.splitlines()


def key(tmp_path, role, mode):
    path = tmp_path / ("private-" + role)
    path.write_bytes(b"private-synthetic-file-content")
    path.chmod(mode)
    return path


def test_preflight_checks_metadata_without_reading_or_changing_key_files(tmp_path):
    files = {
        EVENTS: key(tmp_path, "events", 0o600),
        HOSTED: key(tmp_path, "hosted", 0o400),
        FLEET: key(tmp_path, "fleet", 0o600),
    }
    before = [file.stat() for file in files.values()]
    assert check(
        tmp_path, files, "--gid", str(before[0].st_gid), "--require", "events", "hosted", "fleet"
    ) == (0, ["events ok", "hosted ok", "fleet ok"])
    assert [file.stat() for file in files.values()] == before
    assert set(tmp_path.iterdir()) == set(files.values())


def test_metadata_mismatches_are_reported_together_without_paths_or_values(tmp_path):
    files = {
        EVENTS: key(tmp_path, "events", 0o640),
        HOSTED: key(tmp_path, "hosted", 0o600),
        FLEET: key(tmp_path, "fleet", 0o604),
    }
    uid = files[EVENTS].stat().st_uid
    gid = files[EVENTS].stat().st_gid
    assert check(tmp_path, files, "--uid", str(uid + 1), "--gid", str(gid + 1)) == (
        1,
        ["events owner group permissions", "hosted owner permissions", "fleet owner permissions"],
    )


def test_preflight_rejects_symlinks_fifos_and_directories_without_opening_them(tmp_path):
    link = tmp_path / "private-link"
    link.symlink_to(key(tmp_path, "target", 0o600))
    fifo = tmp_path / "private-fifo"
    os.mkfifo(fifo)
    assert check(tmp_path, {EVENTS: link, HOSTED: tmp_path, FLEET: fifo}) == (
        1,
        ["events symlink", "hosted not_regular", "fleet not_regular"],
    )


def test_unconfigured_mounts_are_optional_unless_explicitly_required(tmp_path):
    assert check(tmp_path, {}) == (
        0,
        ["events unconfigured", "hosted unconfigured", "fleet unconfigured"],
    )
    assert check(
        tmp_path,
        {EVENTS: "private-relative", HOSTED: tmp_path / "private-missing"},
        "--require",
        "fleet",
    ) == (1, ["events relative_path", "hosted unavailable", "fleet missing"])
