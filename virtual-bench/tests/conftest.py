"""Test options for the virtual-bench suite.

``slow`` tests (the golden-reference benchmark on every board profile, switching converters)
are skipped unless ``--run-slow`` is given or ``TESSERA_RUN_SLOW=1`` (or the older
``TESSERA_SLOW_SPICE=1``) is set.
"""

from __future__ import annotations

import os

import pytest


def pytest_addoption(parser):
    parser.addoption("--run-slow", action="store_true", default=False,
                     help="also run tests marked slow (golden benchmark on every profile, converters)")


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: long-running (minutes); needs --run-slow or TESSERA_RUN_SLOW=1")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-slow") or "1" in (os.environ.get("TESSERA_RUN_SLOW"), os.environ.get("TESSERA_SLOW_SPICE")):
        return
    skip = pytest.mark.skip(reason="slow: run with --run-slow or TESSERA_RUN_SLOW=1")
    for item in items:
        if item.get_closest_marker("slow") is not None:
            item.add_marker(skip)
