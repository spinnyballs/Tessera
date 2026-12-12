"""Shared fixtures for the daemon tests."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolated_calibration_store(tmp_path, monkeypatch):
    """Never read or write the developer's real per-board calibration (~/.tessera/calibration)."""
    monkeypatch.setenv("TESSERA_CALIBRATION_DIR", str(tmp_path / "calibration"))
    yield
    from virtual_bench.bench_api import _ACTIVE_CALIBRATIONS, use_stack_policy

    _ACTIVE_CALIBRATIONS.clear()
    use_stack_policy(None)
