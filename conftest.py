"""Root hooks: the worker fence's two marks (hermetic suites design v2, Lever B2)."""

from __future__ import annotations

import os

import pytest

# Each is skipped when HERMETIC=1.
HERMETIC_MARKS = {
    "needs_localhost": "binds or connects a TCP port on 127.0.0.1",
    "needs_host": "needs the host: a pty, a tmux server that opens one, the real ssh, a sibling repo or a model cache",
}
# A test that uses one of these fixtures, directly or through another fixture, gets its mark.
FIXTURE_MARKS = {
}


def pytest_configure(config):
    for name, why in HERMETIC_MARKS.items():
        config.addinivalue_line("markers", f"{name}: {why}; skipped when HERMETIC=1")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Add the fixture marks, then skip the hermetic marks under HERMETIC=1."""
    for item in items:
        for fixture, mark in FIXTURE_MARKS.items():
            if fixture in getattr(item, "fixturenames", ()):
                item.add_marker(getattr(pytest.mark, mark))
    if os.environ.get("HERMETIC") == "1":
        for item in items:
            for name in HERMETIC_MARKS:
                if item.get_closest_marker(name):
                    item.add_marker(pytest.mark.skip(reason=f"{name}: HERMETIC=1"))
                    break
