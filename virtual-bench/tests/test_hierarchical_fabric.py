"""ADR-004: hierarchical (module-style) fabric shared by both 24-bay builds."""

from __future__ import annotations

from virtual_bench.router import MODULE_CONNECTOR, AutoRouter, LogicalNet
from virtual_bench.spec import (
    BACKPLANE_LANES,
    ONBOARD_LANES,
    PROFILE_TESSERA24,
    PROFILE_TESSERA24_MODULAR,
    TILE_LIBRARY,
    build_board_spec,
    build_hierarchical_board_spec,
)


def _route(spec, nets, tiles=None):
    return AutoRouter(spec).route(nets, tiles or {})


def test_modular_profile_keeps_bays_and_flat_profile_is_unchanged():
    flat = build_board_spec(PROFILE_TESSERA24)
    mod = build_board_spec(PROFILE_TESSERA24_MODULAR)
    assert sorted(mod.bays) == sorted(flat.bays)
    assert [mod.bays[b].module for b in sorted(mod.bays)] == [flat.bays[b].module for b in sorted(flat.bays)]
    # the provisional flat profile is untouched
    assert (flat.total_crosspoint_switches(), flat.ch446q_ic_count(), flat.adg1414_ic_count()) == (5364, 44, 36)
    assert flat.fabric == "flat" and not flat.global_analog_lanes
    # the hierarchical fabric is smaller (16 global lanes, ADR-004 re-run) and has one bench's instruments
    assert (mod.total_crosspoint_switches(), mod.ch446q_ic_count()) == (3564, 34)
    assert mod.total_crosspoint_switches() < flat.total_crosspoint_switches() / 1.5
    assert mod.adg1414_ic_count() < flat.adg1414_ic_count() / 1.5
    assert mod.scope_channels == ["SCOPE_CH1", "SCOPE_CH2", "SCOPE_CH3", "SCOPE_CH4"]
    assert mod.awg_channels == ["AWG1", "AWG2"]
    assert mod.global_analog_lanes == [f"ABUS_G{i}" for i in range(16)]
    assert mod.fpga_hubs() == ["FPGA_CROSSBAR_M0", "FPGA_CROSSBAR_M1", "FPGA_CROSSBAR_M2"]


def test_lane_locality():
    spec = build_board_spec(PROFILE_TESSERA24_MODULAR)
    g = AutoRouter(spec).base_graph
    assert g.has_edge("A0.P1", "ABUS0") and not g.has_edge("A0.P1", "ABUS12")
    assert g.has_edge("A3.P1", "ABUS12") and g.has_edge("A0.P1", "ABUS_G0")
    assert g.has_edge("A0.P1", "HV_ABUS0") and not g.has_edge("A0.P1", "HV_ABUS2") and g.has_edge("A0.P1", "HV_ABUS_G0")
    assert g.has_edge("RC2.T1", "ABUS12") and not g.has_edge("RC2.T1", "ABUS0")
    # instruments sit on the global lanes only
    assert g.has_edge("SCOPE_CH1", "ABUS_G3") and not g.has_edge("SCOPE_CH1", "ABUS0")
    assert g.has_edge("D4.P3", "FPGA_CROSSBAR_M1") and not g.has_edge("D4.P3", "FPGA_CROSSBAR_M0")
    assert g.has_edge("D0.P7", "ABUS_G0") and not g.has_edge("D0.P3", "ABUS_G0")


def test_local_net_stays_local_and_cross_module_net_takes_a_global_lane():
    spec = build_board_spec(PROFILE_TESSERA24_MODULAR)
    tiles = {b: TILE_LIBRARY["OPA172_OPAMP"] for b in ("A0", "A1", "A3")}
    res = _route(spec, [
        LogicalNet("local", [("A0", 6), ("A1", 3)]),
        LogicalNet("cross", [("A0", 1), ("A3", 3)]),
        LogicalNet("to_scope", [("A1", 6), ("SCOPE_CH1", "IN")]),
    ], tiles)
    assert res.success, res.failed_nets
    by = {a.net_name: a for a in res.allocations}
    assert by["local"].resource == "ABUS0"
    assert by["cross"].resource.startswith("ABUS_G")
    assert by["to_scope"].resource.startswith("ABUS_G")
    cross = by["cross"]
    assert all(MODULE_CONNECTOR in b.switches for b in cross.branches)
    assert not any(MODULE_CONNECTOR in b.switches for b in by["to_scope"].branches if b.endpoint == "SCOPE_CH1")
    assert cross.c_bus_shunt_pf > by["local"].c_bus_shunt_pf
    assert cross.r_series_ohm > by["local"].r_series_ohm


def test_digital_nets_use_the_module_fpga_or_a_global_lane():
    spec = build_board_spec(PROFILE_TESSERA24_MODULAR)
    res = _route(spec, [
        LogicalNet("same_module", [("D0", 3), ("D1", 3)], net_class="DIGITAL_PUSH_PULL"),
        LogicalNet("across_bridge", [("D0", 7), ("D3", 7)], net_class="DIGITAL_PUSH_PULL"),
    ])
    assert res.success, res.failed_nets
    by = {a.net_name: a for a in res.allocations}
    assert by["same_module"].resource == "FPGA_CROSSBAR"
    assert by["across_bridge"].resource.startswith("ABUS_G")
    bad = _route(spec, [LogicalNet("across_fpga", [("D0", 3), ("D3", 3)], net_class="DIGITAL_PUSH_PULL")])
    assert not bad.success and "spans modules" in bad.failed_nets[0][1]


def test_onboard_lanes_have_no_connector():
    board = build_hierarchical_board_spec(3, ONBOARD_LANES, profile_id="test-onboard")
    back = build_hierarchical_board_spec(3, BACKPLANE_LANES, profile_id="test-backplane")
    tiles = {b: TILE_LIBRARY["OPA172_OPAMP"] for b in ("A0", "A3")}
    nets = [LogicalNet("cross", [("A0", 1), ("A3", 3)])]
    a_board = _route(board, nets, tiles).allocations[0]
    a_back = _route(back, nets, tiles).allocations[0]
    assert not any(MODULE_CONNECTOR in b.switches for b in a_board.branches)
    assert a_back.c_total_pf > a_board.c_total_pf
    assert board.ch446q_ic_count() == back.ch446q_ic_count()


def test_reference_designs_fit_the_modular_board_and_keep_most_nets_local():
    """The module-aware placer keeps connected parts in one module; the dual-fan design (the
    largest reference design) fits on 8 global lanes, three of them for the bench instruments."""
    from pathlib import Path

    from virtual_bench.bench_api import VirtualBench
    from virtual_bench.design_ir import parse_spice_design
    from virtual_bench.design_map import map_design
    from dual_fan_ref import overrides_for
    from virtual_bench.partitioner import partition_design
    from virtual_bench.placer import apply_placement

    path = Path(__file__).resolve().parents[2] / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"
    dmap = map_design(parse_spice_design(path.name, {path.name: path.read_text(encoding="utf-8")}), overrides=overrides_for(path))
    spec = build_board_spec(PROFILE_TESSERA24_MODULAR)
    p = partition_design(dmap, spec)
    assert p.feasible, [i.message for i in p.issues if i.severity == "error"]
    local = glob = 0
    for sc in p.subccts:
        bench = VirtualBench(spec)
        apply_placement(bench, sc.placement)
        res = bench.route_all()
        assert res.success, res.failed_nets
        for a in res.allocations:
            if spec.is_global_lane(a.resource):
                glob += 1
            else:
                local += 1
    assert local > glob and glob <= 8
