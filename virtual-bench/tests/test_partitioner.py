"""Stage-3 import (ADR-002 §5, issue #45): automatic Sub-CCT partitioning."""

from __future__ import annotations

from pathlib import Path

import pytest

from virtual_bench.design_ir import parse_spice_design
from virtual_bench.design_map import map_design
from dual_fan_ref import overrides_for
from virtual_bench.partitioner import Partition, check_partition, partition_design
from virtual_bench.spec import build_board_spec

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DUAL_FAN = Path(__file__).resolve().parents[2] / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"


def _map(path: Path):
    return map_design(parse_spice_design(path.name, {path.name: path.read_text(encoding="utf-8")}), overrides=overrides_for(path))


@pytest.fixture(scope="module")
def two_stage():
    return _map(FIXTURES / "two_stage_buck.cir")


@pytest.fixture(scope="module")
def sensor_mcu():
    return _map(FIXTURES / "sensor_mcu_adc.cir")


@pytest.fixture(scope="module")
def dual_fan():
    return _map(DUAL_FAN)


def _assert_valid(p: Partition, dmap):
    placeable = {x.ref for x in dmap.parts if x.cls in ("TILE", "PASSIVE", "BLANK")}
    assert placeable <= set(p.assign), "every part that needs a bay is assigned"
    for lp in p.loops:
        assert lp["kept"], lp
    for sc in p.subccts:
        assert sc.fits, sc.unplaced
        for zone, used in sc.bays.items():
            assert used <= p.budget[zone], (sc.name, zone)
        assert sc.routing is None or sc.routing["success"], sc.routing
        assert sc.erc is None or sc.erc["passed"], sc.erc


@pytest.mark.parametrize("fixture", ["two_stage", "sensor_mcu"])
def test_fixtures_partition_within_constraints_on_both_profiles(fixture, request):
    dmap = request.getfixturevalue(fixture)
    results = {}
    for profile in ("rev1", "tessera-24"):
        p = partition_design(dmap, build_board_spec(profile))
        assert p.feasible, [i.message for i in p.issues]
        _assert_valid(p, dmap)
        results[profile] = p
    # the bigger board never needs more boundary nets
    assert len(results["tessera-24"].cut_nets) <= len(results["rev1"].cut_nets)
    assert len(results["tessera-24"].subccts) <= len(results["rev1"].subccts)


def test_two_stage_fits_one_rev1_board_with_project_tiles(two_stage):
    """ADR-003: each op-amp stage and its gain resistors become one project tile, so the two
    stages and the RC between them fit Rev-1's three analog bays without a cut."""
    p = partition_design(two_stage, build_board_spec("rev1"))
    assert p.feasible and len(p.subccts) == 1 and not p.cut_nets
    pts = p.subccts[0].placement.project_tiles
    assert {k: sorted(v["passives"]) for k, v in pts.items()} == {"XU1": ["R1F", "R1G"], "XU2": ["R2F", "R2G"]}
    assert all(v["topology"] == "non_inverting" for v in pts.values())


def test_two_stage_cut_lands_on_the_driven_stage_output(two_stage):
    p = partition_design(two_stage, build_board_spec("rev1"), loop_local=False)
    assert len(p.subccts) == 2
    assert [c["net"] for c in p.cut_nets] == ["s1"]  # op-amp output, not the summing nodes n1/n2
    s1, s2 = p.subccts
    assert {x["net"]: x["direction"] for x in s1.ports} == {"s1": "observe"}
    assert {x["net"]: x["direction"] for x in s2.ports} == {"s1": "drive"}
    assert s2.upstream == [1]
    assert s1.ports[0]["tap"].startswith("SCOPE") and s2.ports[0]["tap"].startswith("AWG")
    # each op-amp stays with its own feedback network
    loops = {tuple(lp["refs"]) for lp in p.loops}
    assert ("R1F", "R1G", "XU1") in loops or any({"R1F", "XU1"} <= set(lp) for lp in loops)


def test_sensor_mcu_adc_on_rev1_splits_only_on_data_and_a_buffer(sensor_mcu):
    p = partition_design(sensor_mcu, build_board_spec("rev1"))
    assert len(p.subccts) == 2
    adc = p.assign["XADC"]
    mcu = p.assign["XMCU"]
    assert adc != mcu  # 2U + 2U does not fit 3 digital bays
    data = [c for c in p.cut_nets if c["kind"] == "virtual"]
    assert {c["net"] for c in data} >= {"code0", "code1"}
    adc_side = p.subcct(adc)
    assert all(x["direction"] == "observe" for x in adc_side.ports if x["kind"] == "virtual")


def test_dual_fan_24_bay_fits_and_rev1_reports_why_not(dual_fan):
    big = partition_design(dual_fan, build_board_spec("tessera-24"))
    assert big.feasible, [i.message for i in big.issues]
    _assert_valid(big, dual_fan)
    assert len(big.subccts) <= 3

    # with the loops routed through the matrix (project tiles off) the INA does not fit Rev-1
    small = partition_design(dual_fan, build_board_spec("rev1"), loop_local=False)
    assert not small.feasible
    msgs = " ".join(i.message for i in small.issues if i.severity == "error")
    assert "XINA.XU1" in msgs and "does not fit" in msgs  # the INA input stage loop needs more than 3 analog bays
    assert len(big.cut_nets) <= len(small.cut_nets)
    # the I2C bus between the MCU and the level shifter can only be cut as SIM-ONLY
    assert any(c["bus"] for c in small.cut_nets)


def test_dual_fan_with_skipped_parts_fits_one_24_bay_board():
    """Left SKIPPED (the import default), the five parts with no tile take no bay: one Sub-CCT."""
    dm = map_design(parse_spice_design(DUAL_FAN.name, {DUAL_FAN.name: DUAL_FAN.read_text(encoding="utf-8")}))
    assert dm.counts()["SKIPPED"] == 5
    part = partition_design(dm, build_board_spec("tessera-24"))
    assert part.feasible and len(part.subccts) == 1
    _assert_valid(part, dm)


def test_dual_fan_project_tiles_shrink_the_analog_zone(dual_fan):
    """ADR-003 on the dual-fan: the INA and the TIA ride on project tiles, the reference dividers on
    PT-S4 strap tiles; analog bays drop to 7 on tessera-24 (11 before ADR-003) and the design now fits Rev-1.
    The 8th is the PT-G4 that takes S2's three filter caps off the RC banks (bay GND pad return, placer step 4)."""
    def analog(p):
        return sum(s.bays.get("ANALOG", 0) for s in p.subccts)

    spec = build_board_spec("tessera-24")
    old = partition_design(dual_fan, spec, loop_local=False)
    new = partition_design(dual_fan, spec)
    assert analog(new) == 8 and analog(old) > analog(new)
    pts = {k: v for s in new.subccts for k, v in (s.placement.project_tiles or {}).items()}
    assert set(pts) == {"XINA", "XTIA"}
    assert pts["XINA"]["base_tile"] == "OPA4172_QUAD" and pts["XINA"]["topology"] == "ina_3oa"
    assert sorted(pts["XINA"]["pins"]) == ["tcf_n", "tcf_p", "temp_amp", "vref_ina"]
    assert pts["XTIA"]["topology"] == "tia"
    tiles = [pid for s in new.subccts for pid in s.placement.tiles.values()]
    assert tiles.count("PT_S4") == 2 and "PASSIVE_RC_PAIR" not in tiles
    # no loop part, and no PASSIVE_MATRIX_RATIO divider, crosses the matrix
    msgs = [i.message for s in new.subccts for i in s.placement.issues]
    assert not [m for m in msgs if m.startswith(("LOOP_PASSIVE_ROUTED", "PASSIVE_MATRIX_RATIO"))]
    old_msgs = [i.message for s in old.subccts for i in s.placement.issues]
    assert sum(m.startswith("LOOP_PASSIVE_ROUTED") for m in old_msgs) == 9
    rev1 = partition_design(dual_fan, build_board_spec("rev1"))
    assert rev1.feasible
    _assert_valid(rev1, dual_fan)


def test_manual_assignment_is_rechecked_and_split_loops_are_refused(two_stage):
    spec = build_board_spec("tessera-24")
    auto = partition_design(two_stage, spec)
    assign = dict(auto.assign)
    assign["XU2"] = 2  # stage 2 op-amp alone: its feedback resistors must follow it
    p = check_partition(two_stage, spec, assign, moved=["XU2"])
    assert p.method == "manual"
    assert p.assign["R2F"] == p.assign["R2G"] == p.assign["XU2"] == 2
    assert any("Feedback loop" in i.message for i in p.issues)
    assert all(lp["kept"] for lp in p.loops)
    # moving the whole second stage is fine
    for ref in ("XU2", "R2F", "R2G", "RO", "RLP", "CLP"):
        assign[ref] = 2
    p2 = check_partition(two_stage, spec, assign)
    assert p2.feasible, [i.message for i in p2.issues]
    assert [c["net"] for c in p2.cut_nets] == ["s1"]


def test_partition_round_trips_through_json(dual_fan):
    p = partition_design(dual_fan, build_board_spec("tessera-24"), verify=False)
    again = Partition.from_dict(p.to_dict())
    assert again.to_dict() == p.to_dict()
