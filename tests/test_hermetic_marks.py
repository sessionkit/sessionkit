"""The needs_localhost and needs_host marks (the root conftest.py)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.needs_localhost
def test_sample_localhost():
    pass


@pytest.mark.needs_host
def test_sample_host():
    pass


def test_sample_plain():
    pass


def _run(hermetic: bool):
    env = dict(os.environ)
    env.pop("HERMETIC", None)
    if hermetic:
        env["HERMETIC"] = "1"
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
         "-p", "no:xdist", "--strict-markers", "-k", "sample", str(Path(__file__).resolve())],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )


def test_hermetic_skips_both_marks_and_names_them():
    r = _run(True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 passed, 2 skipped" in r.stdout, r.stdout
    assert "needs_localhost: HERMETIC=1" in r.stdout
    assert "needs_host: HERMETIC=1" in r.stdout


def test_without_hermetic_all_three_run():
    r = _run(False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "3 passed" in r.stdout, r.stdout
