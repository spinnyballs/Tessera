"""Research lessons applied to the twin (docs/research/jumperless-lessons.md, similar-projects.md).

* per-board calibration consumed by the router and the twin (calibration.py)
* parallel path stacking and sticky re-routes (router.StackPolicy, AutoRouter.route(previous=...))
* force/sense separation ERC rule (erc.check_force_sense, code FORCE_SENSE_SHARED)
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from virtual_bench.bench_api import VirtualBench
from virtual_bench.calibration import BoardCalibration, CalibrationError, CalibrationStore, hop_key
from virtual_bench.router import AutoRouter, LogicalNet, StackPolicy
from virtual_bench.spec import BOARD_PROFILES, SWITCH_MODELS, build_board_spec

CH = SWITCH_MODELS["CH446Q_PASS"].r_on
POGO = SWITCH_MODELS["POGO_CONTACT"].r_on

ALL_PROFILES = ("rev1", "tessera-24", "tessera-24-modular", "tessera-24-a4")


def _divider_bench(profile: str = "rev1", **kw) -> VirtualBench:
    """The PR 80 shape: the DMM/SMU feeds two reference-divider legs on PT-S4 tiles over the matrix."""
    bench = VirtualBench(build_board_spec(profile), **kw)
    bench.place_tile("A1", "PT_S4")
    bench.place_tile("A2", "PT_S4")
    bench.connect_net(LogicalNet("V3V3", [("DMM_SMU", "OUT"), ("A1", 7), ("A2", 7)], max_voltage_v=3.3))
    return bench


def _alloc(res, name):
    return next(a for a in res.allocations if a.net_name == name)


def test_all_profiles_are_covered():
    assert set(ALL_PROFILES) <= set(BOARD_PROFILES)


# ---------------------------------------------------------------- calibration


def test_datasheet_calibration_changes_nothing():
    spec = build_board_spec("rev1")
    plain = AutoRouter(spec)
    cal = AutoRouter(spec, calibration=BoardCalibration.datasheet("rev1"))
    for u, v, d in plain.base_graph.edges(data=True):
        assert cal.base_graph.edges[u, v]["r_on"] == pytest.approx(d["r_on"])


def test_measured_switch_lane_and_hop_values_reach_the_route():
    spec = build_board_spec("rev1")
    table = {
        "profile_id": "rev1",
        "board_serial": "TS1-0001",
        "switch_r_on": {"CH446Q_PASS": 80.0},
        "lane_r_on": {"ABUS1": 50.0},
        "hop_r_on": {hop_key("A1.P7", "ABUS2"): 40.0},
    }
    cal = BoardCalibration.from_dict(table, spec=spec, graph=AutoRouter(spec).base_graph)
    assert cal.source == "measured" and cal.measured_at
    g = AutoRouter(spec, calibration=cal).base_graph
    assert g.edges["A1.P7", "ABUS0"]["r_on"] == pytest.approx(POGO + 80.0)  # model override
    assert g.edges["A1.P7", "ABUS1"]["r_on"] == pytest.approx(POGO + 50.0)  # lane override
    assert g.edges["A1.P7", "ABUS2"]["r_on"] == pytest.approx(POGO + 40.0)  # one crosspoint
    assert g.edges["A2.P7", "ABUS2"]["r_on"] == pytest.approx(POGO + 80.0)


def test_router_prefers_the_lowest_resistance_lane_on_a_measured_board():
    spec = build_board_spec("rev1")
    net = LogicalNet("SIG", [("A1", 3), ("A2", 3)], net_class="ANALOG_SIGNAL")
    first = AutoRouter(spec).route([net]).allocations[0].resource
    cal = BoardCalibration(profile_id="rev1", source="measured", lane_r_on={"ABUS2": 30.0})
    best = AutoRouter(spec, calibration=cal).route([net]).allocations[0]
    assert first == "ABUS0" and best.resource == "ABUS2"
    assert best.r_series_ohm == pytest.approx(2 * (POGO + 30.0), abs=0.01)


def test_calibration_for_another_board_or_with_bad_values_is_refused():
    spec = build_board_spec("rev1")
    g = AutoRouter(spec).base_graph
    with pytest.raises(CalibrationError, match="another board|'tessera-24'"):
        BoardCalibration.from_dict({"profile_id": "tessera-24", "switch_r_on": {"CH446Q_PASS": 60}}, spec=spec)
    with pytest.raises(CalibrationError, match="Unknown lane"):
        BoardCalibration.from_dict({"profile_id": "rev1", "lane_r_on": {"ABUS99": 60}}, spec=spec, graph=g)
    with pytest.raises(CalibrationError, match="does not exist"):
        BoardCalibration.from_dict({"profile_id": "rev1", "hop_r_on": {"A1.P7|PWR_VIN_BUS": 1}}, spec=spec, graph=g)
    with pytest.raises(CalibrationError, match="outside"):
        BoardCalibration.from_dict({"profile_id": "rev1", "switch_r_on": {"CH446Q_PASS": -5}}, spec=spec)
    with pytest.raises(CalibrationError, match="Unknown switch model"):
        BoardCalibration.from_dict({"profile_id": "rev1", "switch_r_on": {"CH999": 5}}, spec=spec)
    bench = VirtualBench(spec)
    with pytest.raises(ValueError, match="another board|is for board profile"):
        bench.set_calibration(BoardCalibration(profile_id="tessera-24", lane_r_on={"ABUS0": 1.0}))


def test_calibration_store_round_trip_is_kept_apart_from_board_state(tmp_path: Path):
    spec = build_board_spec("tessera-24-modular")
    store = CalibrationStore(tmp_path)
    assert store.load(spec).is_datasheet  # nothing measured yet
    cal = BoardCalibration(profile_id=spec.profile_id, board_serial="M-7", source="measured",
                           switch_r_on={"CH446Q_PASS": 58.0})
    path = store.save(cal)
    assert path.parent == tmp_path and json.loads(path.read_text())["board_serial"] == "M-7"
    back = store.load(spec)
    assert back.switch_r_on == {"CH446Q_PASS": 58.0}
    # a reset of the board does not touch it
    bench = VirtualBench(spec, calibration=back)
    bench.clear_board()
    assert bench.calibration.board_serial == "M-7"
    # a broken file falls back to datasheet values and says why
    path.write_text("{not json")
    assert store.load(spec).is_datasheet and store.load_error()
    store.save(BoardCalibration.datasheet(spec.profile_id))
    assert not path.exists()


def test_calibrated_resistance_reaches_the_spice_back_annotation():
    bench = _divider_bench(stack_policy=StackPolicy.from_preset("off"))
    bench.route_all()
    r0 = _alloc(bench.last_routing, "V3V3").r_series_ohm
    bench.set_calibration(BoardCalibration(profile_id="rev1", source="measured", switch_r_on={"CH446Q_PASS": 100.0}))
    a = _alloc(bench.last_routing, "V3V3")
    assert a.r_series_ohm == pytest.approx(r0 - 2 * CH + 200.0, abs=0.01)
    text = bench.export_spice_netlist().spice_text
    assert "100.03" in text  # pogo 0.03 + measured 100 ohm on the bay pins' branches


# ---------------------------------------------------------------- stacking


def test_dc_feed_gets_two_parallel_paths_and_half_the_resistance():
    bench = _divider_bench()
    a = _alloc(bench.route_all(), "V3V3")
    assert a.paths == 2 and len(a.stack_buses) == 1 and a.stack_buses[0] in a.buses_allocated
    assert a.r_series_single_ohm == pytest.approx(2 * (POGO + CH), abs=0.01)
    # the pin contact is shared, only the switch is paralleled
    assert a.r_series_ohm == pytest.approx(2 * (POGO + CH / 2), abs=0.01)
    assert all(b.paths == 2 for b in a.branches)
    # and the price: a second lane's capacitance
    off = _alloc(_divider_bench(stack_policy=StackPolicy.from_preset("off")).route_all(), "V3V3")
    assert off.paths == 1 and a.c_total_pf > off.c_total_pf + 20


def test_signals_are_not_stacked_by_default_but_are_with_the_all_preset():
    nets = [LogicalNet("SIG", [("A1", 3), ("A2", 3)], net_class="ANALOG_SIGNAL")]
    spec = build_board_spec("rev1")
    assert AutoRouter(spec, stack_policy=StackPolicy()).route(nets).allocations[0].paths == 1
    assert AutoRouter(spec, stack_policy=StackPolicy.from_preset("all")).route(nets).allocations[0].paths == 2
    nets[0].stack = 3
    assert AutoRouter(spec, stack_policy=StackPolicy()).route(nets).allocations[0].paths == 3
    nets[0].stack = 1
    assert AutoRouter(spec, stack_policy=StackPolicy.from_preset("all")).route(nets).allocations[0].paths == 1


def test_ground_returns_get_three_paths():
    bench = VirtualBench(build_board_spec("rev1"))
    bench.place_tile("A1", "PT_Q4")
    bench.connect_net(LogicalNet("GND_RETURN", [("GND", "RAIL"), ("RC0", "T2"), ("RC1", "T2")], net_class="RAIL"))
    a = _alloc(bench.route_all(), "GND_RETURN")
    assert a.paths == 3


def test_stacking_never_takes_a_lane_another_net_needs():
    """Fill the fabric with single-path signals: the DC feed may stack only on what is left."""
    spec = build_board_spec("rev1")
    bench = _divider_bench()
    bench.place_tile("A0", "PT_Q4")
    for p in range(1, 9):
        if p == 7:
            continue
        bench.connect_net(LogicalNet(f"S{p}", [("A0", p), ("A1", p if p != 7 else 8)], net_class="ANALOG_SIGNAL"))
    res = bench.route_all()
    assert res.success, res.failed_nets
    used = [b for a in res.allocations for b in a.buses_allocated]
    assert len(used) == len(set(used))  # no lane twice
    # every net routed even though stacking ran; spare lanes are reported
    assert {a.net_name for a in res.allocations} == {n.name for n in bench.nets}
    assert isinstance(res.spare_lanes, dict)
    assert spec  # silence


def test_global_lanes_keep_a_reserve_on_module_boards():
    spec = build_board_spec("tessera-24-modular")
    pol = StackPolicy(reserve_global_lanes=len(spec.global_analog_lanes))  # reserve everything
    m0 = next(b for b, bay in spec.bays.items() if bay.zone == "ANALOG" and bay.module == 0)
    m1 = next(b for b, bay in spec.bays.items() if bay.zone == "ANALOG" and bay.module == 1)
    net = LogicalNet("X", [("DMM_SMU", "OUT"), (m0, 7), (m1, 7)], max_voltage_v=3.3)
    bench = VirtualBench(spec, stack_policy=pol)
    bench.place_tile(m0, "PT_S4")
    bench.place_tile(m1, "PT_S4")
    bench.connect_net(net)
    a = _alloc(bench.route_all(), "X")
    assert a.resource in spec.global_analog_lanes and a.paths == 1
    bench.set_stack_policy(StackPolicy(reserve_global_lanes=0))
    assert _alloc(bench.last_routing, "X").paths == 2


@pytest.mark.parametrize("profile", ALL_PROFILES)
def test_stacking_and_force_sense_work_on_every_profile(profile):
    bench = VirtualBench(build_board_spec(profile))
    spec = bench.spec
    bays = [b for b, bay in spec.bays.items() if bay.zone == "ANALOG"][:2]
    for b in bays:
        bench.place_tile(b, "PT_S4")
    bench.connect_net(LogicalNet("V3V3", [("DMM_SMU", "OUT")] + [(b, 7) for b in bays], max_voltage_v=3.3))
    a = _alloc(bench.route_all(), "V3V3")
    assert a.paths == 2, (profile, a.buses_allocated)
    w = [w for w in bench.run_erc().warnings if w.code == "FORCE_SENSE_SHARED"]
    assert w and w[0].fix["paths"] == 2


# ---------------------------------------------------------------- sticky re-route


def test_reroutes_are_sticky_and_report_moves():
    spec = build_board_spec("rev1")
    bench = VirtualBench(spec, stack_policy=StackPolicy.from_preset("off"))
    bench.place_tile("A0", "PT_Q4")
    bench.place_tile("A1", "PT_Q4")
    bench.connect_net(LogicalNet("B", [("A0", 2), ("A1", 2)], net_class="ANALOG_SIGNAL"))
    first = {a.net_name: a.resource for a in bench.route_all().allocations}
    # a net that sorts first and would take ABUS0 on a fresh route
    bench.connect_net(LogicalNet("A", [("A0", 1), ("A1", 1)], net_class="ANALOG_SIGNAL"))
    res = bench.route_all()
    after = {a.net_name: a.resource for a in res.allocations}
    assert after["B"] == first["B"] and "B" in res.kept_nets and res.moved_nets == []
    assert after["A"] != after["B"]
    # unchanged nets, same result
    assert {a.net_name: a.resource for a in bench.route_all().allocations} == after
    # from scratch is still possible
    fresh = bench.route_all(fresh=True)
    assert fresh.kept_nets == [] and fresh.success


def test_a_net_that_cannot_keep_its_lane_is_reported_as_moved():
    spec = build_board_spec("rev1")
    router = AutoRouter(spec)
    a = LogicalNet("A", [("A0", 1), ("A1", 1)], net_class="ANALOG_SIGNAL")
    prev = router.route([a])
    lane = prev.allocations[0].resource
    # pretend the previous lane was somewhere it can no longer be: forge it onto an HV lane
    prev.allocations[0].resource = "HV_ABUS0"
    prev.allocations[0].buses_allocated = ["HV_ABUS0"]
    res = router.route([a], previous=prev)
    assert res.moved_nets == ["A"] and res.allocations[0].resource == lane


# ---------------------------------------------------------------- force / sense ERC


def _fs(bench):
    return [w for w in bench.run_erc().warnings if w.code == "FORCE_SENSE_SHARED"]


def test_reference_feed_through_the_matrix_is_flagged_with_the_pad_fix_first():
    bench = _divider_bench(stack_policy=StackPolicy.from_preset("off"))
    bench.route_all()
    (w,) = _fs(bench)
    assert w.net_name == "V3V3" and "DMM/SMU" in w.message
    fix = w.fix
    assert fix["kind"] == "force_sense" and fix["paths"] == 1
    # the instrument tap has no pogo contact: CH446Q + (pogo + CH446Q)
    assert fix["shared_r_ohm"] == pytest.approx(POGO + 2 * CH, abs=0.01)
    ids = [o["id"] for o in fix["options"]]
    assert ids[0] == "rail_pad" and "stack" in ids and "kelvin" in ids
    assert "VPOS" in w.hint
    stack = next(o for o in fix["options"] if o["id"] == "stack")
    assert stack["action"] == {"id": "stack_net", "arg": "V3V3", "paths": 3}
    assert stack["error_mv_after"] < fix["error_mv"]
    kelvin = next(o for o in fix["options"] if o["id"] == "kelvin")
    assert kelvin["hardware"] is True and "#13" in kelvin["detail"]


def test_stacking_shrinks_the_force_sense_error():
    off = _divider_bench(stack_policy=StackPolicy.from_preset("off"))
    off.route_all()
    on = _divider_bench()
    on.route_all()
    e_off = _fs(off)[0].fix["error_mv"]
    e_on = _fs(on)[0].fix["error_mv"]
    assert e_on == pytest.approx(e_off * (POGO + CH) / (POGO + 2 * CH), rel=0.01)


def test_feeding_from_the_bay_pad_clears_it():
    bench = VirtualBench(build_board_spec("rev1"))
    bench.place_tile("A1", "PT_S4")
    bench.place_tile("A2", "PT_S4")
    bench.set_rail("A1", "VPOS", 3.3)
    bench.connect_net(LogicalNet("MID", [("A1", 6), ("A2", 2)], max_voltage_v=1.0))
    bench.route_all()
    assert _fs(bench) == []


def test_ground_return_through_the_matrix_suggests_a_pad_return():
    bench = VirtualBench(build_board_spec("rev1"))
    bench.connect_net(LogicalNet("GND_RETURN", [("GND", "RAIL"), ("RC0", "T2"), ("RC1", "T2")], net_class="RAIL"))
    bench.route_all()
    (w,) = _fs(bench)
    assert w.fix["options"][0]["id"] == "gnd_pad" and w.fix["pad"] == "GND"
    assert w.fix["error_pct"] is None  # a 0 V node: absolute mV only


def test_loop_nodes_and_meter_only_nets_are_not_flagged():
    bench = VirtualBench(build_board_spec("rev1"))
    bench.place_tile("A0", "OPA172_OPAMP")
    bench.place_tile("A1", "PT_Q4")
    inn = next(p for p, d in bench.seated_tiles["A0"].pins.items() if d.role == "ANALOG_IN")
    # SMU forcing current into a TIA virtual ground with its feedback leg: loop node
    bench.connect_net(LogicalNet("PD_IN", [("DMM_SMU", "OUT"), ("A0", inn), ("A1", 1)], max_voltage_v=0.5))
    # an AWG measured by the scope and nothing else: no current through the shared hop
    bench.connect_net(LogicalNet("STIM", [("AWG1", "OUT"), ("SCOPE_CH1", "IN")], max_voltage_v=1.0))
    bench.route_all()
    assert _fs(bench) == []


def test_an_awg_feeding_a_load_and_a_scope_is_flagged():
    """The scope reads the lane, not the AWG: it sees the drop across the AWG's own hops."""
    bench = VirtualBench(build_board_spec("rev1"))
    bench.place_tile("A1", "PT_Q4")
    bench.connect_net(LogicalNet("STIM", [("AWG1", "OUT"), ("SCOPE_CH1", "IN"), ("A1", 1)], max_voltage_v=1.0))
    bench.route_all()
    (w,) = _fs(bench)
    assert "SCOPE_CH1" in w.message and w.fix["shared_r_ohm"] == pytest.approx(CH, abs=0.01)
    assert [o["id"] for o in w.fix["options"]][:1] == ["stack"]
