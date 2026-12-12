"""Sanity checks for the one-board 24-bay (ADR-004 option A') floorplan script."""

import importlib.util
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "one_board_a4", Path(__file__).resolve().parents[1] / "scripts" / "one_board_a4.py"
)
ob = importlib.util.module_from_spec(_SPEC)
sys.modules["one_board_a4"] = ob  # dataclasses look the module up while it loads
_SPEC.loader.exec_module(ob)


def test_floorplan_fits_a4_without_overlaps():
    fp = ob.a4_floorplan(95.0)
    bays = fp["bays"]
    assert len(bays) == 24
    assert sorted(b.name for b in bays if b.kind == "analog") == sorted(f"A{i}" for i in range(9))
    for b in bays:
        assert ob.EDGE_MM <= b.x and b.x + b.w <= ob.A4_W_MM - ob.EDGE_MM
        assert ob.EDGE_MM - 1e-9 <= b.y and b.y + b.h <= fp["strip_top"]
    for i, a in enumerate(bays):
        for c in bays[i + 1:]:
            assert a.x + a.w <= c.x or c.x + c.w <= a.x or a.y + a.h <= c.y or c.y + c.h <= a.y, (a.name, c.name)


def test_pitch_is_capped_to_the_board():
    assert ob.a4_floorplan(500.0)["pitch"] < 110.0


def test_onboard_lane_is_lighter_than_backplane_lane(capsys):
    lanes = ob.lane_parasitics(ob.a4_floorplan(95.0))
    assert 30.0 < lanes["onboard_pf"] < lanes["backplane_pf"]
