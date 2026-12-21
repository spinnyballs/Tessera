"""Trimmed power-bay switch matrix (docs/hardware/power-relay-study.md, decided 2026-12-22)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dual_fan_ref import DUAL_FAN, DUAL_FAN_BLANK_TILES  # noqa: E402

from studio.backend.simulated import PRESETS  # noqa: E402
from virtual_bench.bench_api import VirtualBench  # noqa: E402
from virtual_bench.design_ir import parse_spice_design  # noqa: E402
from virtual_bench.design_map import map_design  # noqa: E402
from virtual_bench.partitioner import partition_design  # noqa: E402
from virtual_bench.placer import apply_placement  # noqa: E402
from virtual_bench.router import AutoRouter, LogicalNet  # noqa: E402
from virtual_bench.spec import (  # noqa: E402
    BOARD_PROFILES,
    FULL_POWER_MATRIX,
    LIVE_RAIL_BUSES,
    SWITCH_MODELS,
    TILE_LIBRARY,
    build_board_spec,
)
from virtual_bench.spice_backannotate import export_route_subckt  # noqa: E402

BUCK, COIL, SHUNT = (TILE_LIBRARY[k] for k in ("TPS5430_BUCK", "INDUCTOR_10UH", "SHUNT_100MOHM"))
PROFILES = list(BOARD_PROFILES)
R_CONTACT, R_SWITCH = SWITCH_MODELS["POWER_CONTACT"].r_on, SWITCH_MODELS["POWER_RELAY"].r_on


def _buck_nets() -> list:
    """24 V in, buck in P0, its inductor in the partner bay P1, output to the E-load, sensed by P0.P4."""
    return [
        LogicalNet("VIN", [("P0", 1), ("VIN_PWR", "RAIL")], est_current_ma=800.0, max_voltage_v=24.0),
        LogicalNet("SW", [("P0", 2), ("P1", 1)], est_current_ma=2000.0, max_voltage_v=24.0),
        LogicalNet("VOUT", [("P1", 2), ("P0", 4), ("ELOAD", "IN")], est_current_ma=2000.0, max_voltage_v=5.0),
        LogicalNet("GND_RET", [("P0", 3), ("P1", 3), ("PGND", "RAIL")], est_current_ma=2000.0, max_voltage_v=0.0),
    ]


def _bench(profile: str, preset: str, matrix=None) -> VirtualBench:
    spec = build_board_spec(profile)
    if matrix is not None:
        spec.power_matrix = matrix
    bench = VirtualBench(spec)
    p = PRESETS[preset]
    for bay, part in p["tiles"].items():
        bench.place_tile(bay, part)
    for bay, rails in p["rails"].items():
        for rail, v in rails.items():
            bench.set_rail(bay, rail, float(v))
    for n in p["nets"]:
        bench.connect_net(LogicalNet(**{**n, "endpoints": [tuple(e) for e in n["endpoints"]]}))
    bench.route_all()
    return bench


def _codes(bench: VirtualBench) -> set:
    return {e.code for e in bench.run_erc().errors}


@pytest.mark.parametrize("profile", PROFILES)
def test_twenty_power_switches_and_two_sense_switches_per_module(profile):
    spec = build_board_spec(profile)
    g = AutoRouter(spec).base_graph
    ends = {bid: [] for bid in spec.zone_bays("POWER")}
    for u, v, d in g.edges(data=True):
        for n in (u, v):
            if g.nodes[n].get("kind") == "BAY_PIN" and g.nodes[n]["zone"] == "POWER":
                ends[g.nodes[n]["bay_id"]].append((d["switches"], d.get("taps")))
    for bid, rows in ends.items():
        assert sum("POWER_RELAY" in sw for sw, _ in rows) == 10, bid
        assert len({taps for sw, taps in rows if "POWER_SENSE" in sw}) == 1, bid
    assert spec.power_matrix.switches_per_bay() == (10, 1)
    assert len(ends) * 10 // spec.num_modules == 20


@pytest.mark.parametrize("profile", PROFILES)
def test_buck_and_partner_inductor_route_over_the_link(profile):
    spec = build_board_spec(profile)
    res = AutoRouter(spec).route(_buck_nets(), {"P0": BUCK, "P1": COIL})
    assert res.success, res.failed_nets
    by = {a.net_name: a for a in res.allocations}
    assert by["SW"].resource == "PWR_LINK_P0_P1"
    # one switch in the path, not two, and no backplane connector
    assert by["SW"].r_series_ohm == pytest.approx(2 * R_CONTACT + R_SWITCH, abs=1e-3)
    assert by["VIN"].resource == "PWR_VIN_BUS"
    assert by["GND_RET"].resource == "PWR_PGND_BUS"
    assert "POWER_RELAY" not in by["GND_RET"].switches_used  # P3 is copper
    # the sense tap does not count as path resistance
    assert by["VOUT"].r_series_ohm < 0.1


def test_open_switches_on_the_switch_node():
    """The study's count: 9 open MOSFET pairs hang on a buck's switch node, plus one sense switch."""
    res = AutoRouter(build_board_spec("rev1")).route(_buck_nets(), {"P0": BUCK, "P1": COIL})
    sw = next(a for a in res.allocations if a.net_name == "SW")
    pair, sense = SWITCH_MODELS["POWER_RELAY"].c_oss * 1e12, SWITCH_MODELS["POWER_SENSE"].c_oss * 1e12
    assert sum(b.c_off_pf for b in sw.branches) == pytest.approx(9 * pair + sense)
    assert sw.c_bus_shunt_pf == 0.0


@pytest.mark.parametrize("profile", [p for p in PROFILES if p != "rev1"])
def test_dual_fan_keeps_ordinary_nets_off_live_rails(profile):
    bench = _bench(profile, "dual_fan_demo")
    assert bench.last_routing.success, bench.last_routing.failed_nets
    rails = {n.name: {e[0] for e in n.endpoints} for n in bench.nets}
    for a in bench.last_routing.allocations:
        for bus in a.buses_allocated:
            if bus in LIVE_RAIL_BUSES:
                assert LIVE_RAIL_BUSES[bus] in rails[a.net_name], (a.net_name, bus)
    assert "LIVE_RAIL_SHORT" not in _codes(bench)


def test_erc_catches_a_net_on_a_live_rail_bus():
    """The first matrix put the dual-fan demo's 5 V output on the ground bus without a word from ERC."""
    bench = _bench("tessera-24", "dual_fan_demo", FULL_POWER_MATRIX)
    assert bench.last_routing.success
    hits = {e.net_name: e.message for e in bench.run_erc().errors if e.code == "LIVE_RAIL_SHORT"}
    assert "PGND" in hits["V5"] and "VIN_PWR" in hits["BUCK5_SW"]


def test_sense_pin_only_reads_its_partner():
    tiles = {"P0": BUCK, "P1": COIL}
    res = AutoRouter(build_board_spec("rev1")).route([LogicalNet("PROBE", [("P0", 4), ("SCOPE_CH2", "IN")])], tiles)
    assert not res.success
    assert "P0.P4 is a sense pin" in res.failed_nets[0][1] and "P1.P2" in res.failed_nets[0][1]


def test_ground_pin_cannot_carry_another_net():
    res = AutoRouter(build_board_spec("rev1")).route(
        [LogicalNet("LOW_SIDE", [("P0", 3), ("P1", 1)], est_current_ma=500.0)], {"P0": SHUNT, "P1": SHUNT})
    assert not res.success
    assert "P0.P3 is wired to power ground" in res.failed_nets[0][1]


def test_erc_refuses_a_tile_that_drives_the_ground_pin():
    from dataclasses import replace

    pins = {**SHUNT.pins, 3: replace(SHUNT.pins[3], role="PWR_HIGH_I", name="OUT_B")}
    bench = VirtualBench(build_board_spec("rev1"))
    bench.seated_tiles["P0"] = replace(SHUNT, pins=pins)
    assert "GROUND_TIED_PIN" in _codes(bench)
    bench.seated_tiles["P0"] = SHUNT
    assert "GROUND_TIED_PIN" not in _codes(bench)


def test_sense_branch_reads_ahead_of_the_partner_switch():
    """P4 reads the output before the partner's MOSFET, so the switch drop is not regulated out."""
    spec = build_board_spec("rev1")
    res = AutoRouter(spec).route(_buck_nets(), {"P0": BUCK, "P1": COIL})
    vout = next(a for a in res.allocations if a.net_name == "VOUT")
    branch = {b.endpoint: b for b in vout.branches}
    assert branch["P0.P4"].taps == "P1.P2" and branch["P1.P2"].taps is None
    text = export_route_subckt(vout, spec).spice_text
    r = {ln.split()[0]: ln.split()[1:] for ln in text.splitlines() if ln.startswith(("R_", "L_"))}
    coil = 1 + [b.endpoint for b in vout.branches].index("P1.P2")
    sense = 1 + [b.endpoint for b in vout.branches].index("P0.P4")
    tap = r[f"R_ct_{coil}"][1]
    assert r[f"R_ct_{coil}"][0] == "P1_P2" and float(r[f"R_ct_{coil}"][2]) == pytest.approx(R_CONTACT)
    assert r[f"R_br_{coil}"][0] == tap
    assert r[f"L_br_{sense}"][1] == tap


@pytest.mark.parametrize("profile", PROFILES)
def test_study_matrix_is_still_reproducible(profile):
    spec = build_board_spec(profile)
    spec.power_matrix = FULL_POWER_MATRIX
    g = AutoRouter(spec).base_graph
    bays = spec.zone_bays("POWER")
    n = sum("POWER_RELAY" in d["switches"] for u, v, d in g.edges(data=True)
            if any(g.nodes[x].get("zone") == "POWER" for x in (u, v)))
    assert n == 24 * len(bays)


# --------------------------------------------------------------------------------------- placer


@pytest.mark.parametrize("profile", ["tessera-24", "tessera-24-modular"])
@pytest.mark.parametrize("blank_tiles", [False, True])
def test_placer_seats_a_converter_beside_its_inductor(profile, blank_tiles):
    """The sense switch only reads the partner bay, so seating decides whether these nets route at all.
    With blank tiles reserved for the regulators the power bays fill up, and singles must not split a pair."""
    files = {DUAL_FAN.name: DUAL_FAN.read_text(encoding="utf-8")}
    for lib in DUAL_FAN.parent.glob("*.lib"):
        files[lib.name] = lib.read_text(encoding="utf-8")
    dmap = map_design(parse_spice_design(DUAL_FAN.name, files), overrides=DUAL_FAN_BLANK_TILES if blank_tiles else None)
    spec = build_board_spec(profile)
    bucks = 0
    for sc in partition_design(dmap, spec, loop_local=True).subccts:
        nets = {n["name"]: {tuple(e) for e in n["endpoints"]} for n in sc.placement.nets}
        for bay, part in sc.placement.tiles.items():
            if part != "TPS5430_BUCK":
                continue
            bucks += 1
            mate = spec.bays[bay].span_2u_partner
            assert sc.placement.tiles[mate] == "INDUCTOR_10UH"
            assert any({(bay, 2), (mate, 1)} <= eps for eps in nets.values())  # switch node on the link
            for eps in nets.values():
                assert (bay, 4) not in eps or (mate, 2) in eps  # output sense in reach
        bench = VirtualBench(build_board_spec(profile))
        apply_placement(bench, sc.placement)
        assert bench.last_routing.failed_nets == [], sc.name
    assert bucks == 2
