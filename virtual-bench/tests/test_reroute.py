"""Rip-up and reroute pass and the global-lane budget (literature survey takeaway 4, RT-04).

The first routing pass assigns lanes net by net. These tests pin down what the rip-up pass adds:
it routes nets the first pass left without a lane whenever a lane assignment exists (checked
against an independent bipartite matching), it names the competing nets when none exists, and a
net no lane can reach is reported as a placement problem instead of a full fabric.
"""

from __future__ import annotations

import random

import networkx as nx
import pytest

from virtual_bench.lane_budget import global_lane_budget, global_lane_demand
from virtual_bench.router import AutoRouter, LogicalNet
from virtual_bench.spec import (
    PROFILE_REV1,
    PROFILE_TESSERA24,
    PROFILE_TESSERA24_A4,
    PROFILE_TESSERA24_MODULAR,
    TILE_LIBRARY,
    build_board_spec,
)


def _by_name(res):
    return {a.net_name: a for a in res.allocations}


def test_eload_net_moves_off_the_load_bus_for_a_load_bus_rail():
    """Rev-1: the first pass gives the E-load net PWR_LOAD_BUS, then the LOAD_BUS rail net has nowhere to go."""
    spec = build_board_spec(PROFILE_REV1)
    tiles = {"P0": TILE_LIBRARY["TPS5430_BUCK"], "P1": TILE_LIBRARY["SHUNT_100MOHM"]}
    nets = [LogicalNet("to_eload", [("ELOAD", "IN"), ("P0", 2)]),
            LogicalNet("load_rail", [("LOAD_BUS", "RAIL"), ("P1", 2)])]

    first_pass = AutoRouter(spec, reroute=False).route(nets, tiles)
    assert not first_pass.success and first_pass.failed_nets[0][0] == "load_rail"

    res = AutoRouter(spec).route(nets, tiles)
    assert res.success, res.failed_nets
    by = _by_name(res)
    assert by["load_rail"].resource == "PWR_LOAD_BUS"
    assert by["to_eload"].resource == "PWR_VOUT_BUS"
    assert res.rerouted_nets == ["load_rail"] and res.ripped_up_nets == ["to_eload"]
    assert res.to_dict()["rerouted_nets"] == ["load_rail"]


def _module0_mixed_and_cross_nets(spec):
    """Five digital-to-analog nets on module 0 (4 bridge lines there, so one spills onto a global
    lane), and one cross-module analog net per global lane."""
    tiles = {b: TILE_LIBRARY["RP2040_XIAO"] for b in ("D0", "D1")}
    tiles.update({b: TILE_LIBRARY["PASSIVE_RC_PAIR"] for b in ("A0", "A1", "A2", "A3", "A4")})
    mixed = [LogicalNet(f"M{i}", [ep, ("A0", i + 1)])
             for i, ep in enumerate([("D0", 6), ("D0", 7), ("D0", 8), ("D1", 6), ("D1", 7)])]
    pairs = [(a, b, k) for a, b in (("A1", "A3"), ("A2", "A4")) for k in range(1, 9)]
    cross = [LogicalNet(f"X_{a}_{k}", [(a, k), (b, k)]) for a, b, k in pairs]
    assert len(spec.module_lanes(0)["BRIDGE"]) == 4 and len(cross) == len(spec.global_analog_lanes)
    return tiles, mixed, cross


def test_sticky_reroute_frees_a_global_lane_held_by_a_net_with_a_local_option():
    """Studio routes sticky. A net that spilled onto a global lane keeps it after a bridge line
    frees up, so the first pass runs one cross-module net out of global lanes; the rip-up pass
    moves the spilled net back onto the bridge line."""
    spec = build_board_spec(PROFILE_TESSERA24_MODULAR)
    tiles, mixed, cross = _module0_mixed_and_cross_nets(spec)
    for reroute in (False, True):
        router = AutoRouter(spec, reroute=reroute)
        first = router.route(mixed, tiles)
        assert first.success
        spilled = [a.net_name for a in first.allocations if a.resource.startswith("ABUS_G")]
        assert spilled == ["M4"]
        edit = mixed[1:] + cross  # delete M0 (frees a bridge line), add the cross-module nets
        res = router.route(edit, tiles, previous=first)
        if not reroute:
            assert not res.success and "exhaustion" in res.failed_nets[0][1]
            assert router.route(edit, tiles).success  # "Re-route from scratch" was the only way out
            continue
        assert res.success, res.failed_nets
        assert _by_name(res)["M4"].resource.startswith("BRIDGE")
        assert res.ripped_up_nets == ["M4"] and res.moved_nets == ["M4"]
        assert len(res.rerouted_nets) == 1
        assert set(res.kept_nets) >= {"M1", "M2", "M3"}
        assert global_lane_demand(spec, res)["analog"] == len(spec.global_analog_lanes)


def test_no_lane_assignment_names_the_competing_nets():
    """Two supply nets both tied to VOUT_PWR (the dual-fan import on Rev-1) cannot share its bus."""
    spec = build_board_spec(PROFILE_REV1)
    tiles = {"P0": TILE_LIBRARY["TPS5430_BUCK"], "P1": TILE_LIBRARY["TPS5430_BUCK"]}
    res = AutoRouter(spec).route([LogicalNet("V12", [("P1", 1), ("VOUT_PWR", "RAIL")]),
                                  LogicalNet("V5", [("P0", 1), ("VOUT_PWR", "RAIL")])], tiles)
    assert [n for n, _ in res.failed_nets] == ["V5"]
    why = res.failed_nets[0][1]
    assert "2 net(s) (V5, V12) compete for 1 lane(s) (PWR_VOUT_BUS)" in why and "occupied" in why
    assert not res.rerouted_nets and not res.ripped_up_nets


def test_a_net_no_lane_reaches_is_a_placement_problem():
    """A digital bridge pin wired to a power-relay pin: no lane reaches both, whatever else is routed."""
    spec = build_board_spec(PROFILE_REV1)
    tiles = {"D0": TILE_LIBRARY["RP2040_XIAO"], "P0": TILE_LIBRARY["TPS5430_BUCK"]}
    res = AutoRouter(spec).route([LogicalNet("LX", [("D0", 8), ("P0", 2)])], tiles)
    why = res.failed_nets[0][1]
    assert "placement problem" in why and "P0.P2 has no switch" in why
    # the Studio banner reads "exhaustion / occupied / no free" as a full fabric (issues.ts)
    assert not any(w in why.lower() for w in ("exhaustion", "occupied", "no free"))


def test_cross_module_digital_net_on_non_bridge_pins_names_the_pins():
    spec = build_board_spec(PROFILE_TESSERA24_MODULAR)
    res = AutoRouter(spec).route([LogicalNet("x", [("D0", 3), ("D3", 3)], net_class="DIGITAL_PUSH_PULL")], {})
    why = res.failed_nets[0][1]
    assert "spans modules" in why and "placement problem" in why and "D0.P3, D3.P3 have no switch" in why


# --------------------------------------------------------------------------- exactness, randomised

def _random_modular_edit(spec, rng, kinds="MMLXI", most=22):
    """Random nets on a module board, with each net's lanes worked out independently: M = digital
    to analog on one module, L = analog on one module, X = analog across modules, I = to an instrument."""
    mod_of = {b: spec.bays[b].module for b in spec.bays}
    analog = {m: [(b, p) for b in spec.bays if spec.bays[b].zone == "ANALOG" and mod_of[b] == m
                  for p in spec.bays[b].analog_pins] for m in range(spec.num_modules)}
    bridge = {m: [(b, p) for b in spec.bays if spec.bays[b].zone == "DIGITAL" and mod_of[b] == m
                  for p in spec.bays[b].bridge_pins] for m in range(spec.num_modules)}
    for pool in list(analog.values()) + list(bridge.values()):
        rng.shuffle(pool)
    insts = list(spec.scope_channels) + list(spec.awg_channels) + ["DMM_SMU"]
    rng.shuffle(insts)
    lanes_of = {m: spec.module_lanes(m) for m in range(spec.num_modules)}
    glob = list(spec.global_analog_lanes)
    nets, cands = [], {}

    def add(name, eps, lanes):
        nets.append(LogicalNet(name, eps, net_class="MIXED_BRIDGE" if name[0] == "M" else "ANALOG_SIGNAL"))
        cands[name] = lanes

    for i in range(rng.randint(0, most)):
        kind = rng.choice(kinds)
        m, m2 = rng.sample(range(spec.num_modules), 2)
        if kind == "M" and bridge[m] and analog[m]:
            add(f"M{i}", [bridge[m].pop(), analog[m].pop()], lanes_of[m]["BRIDGE"] + glob)
        elif kind == "L" and len(analog[m]) >= 2:
            add(f"L{i}", [analog[m].pop(), analog[m].pop()], lanes_of[m]["ABUS"] + lanes_of[m]["BRIDGE"] + glob)
        elif kind == "X" and analog[m] and analog[m2]:
            add(f"X{i}", [analog[m].pop(), analog[m2].pop()], glob)
        elif kind == "I" and analog[m] and insts:
            add(f"I{i}", [analog[m].pop(), (insts.pop(), "IN")], glob)
    return nets, cands


def _assignment_exists(nets, cands):
    g = nx.Graph()
    g.add_nodes_from((n.name for n in nets), bipartite=0)
    for n in nets:
        g.add_edges_from((n.name, ("lane", lane)) for lane in cands[n.name])
    match = nx.bipartite.maximum_matching(g, top_nodes=[n.name for n in nets])
    return all(n.name in match for n in nets)


@pytest.mark.parametrize("profile", [PROFILE_TESSERA24_MODULAR, PROFILE_TESSERA24_A4])
def test_reroute_routes_exactly_when_a_lane_assignment_exists(profile):
    spec = build_board_spec(profile)
    rng = random.Random(2026)
    router, first_pass_only = AutoRouter(spec), AutoRouter(spec, reroute=False)
    rescued = 0
    for _ in range(150):
        # an edit session: digital-to-analog nets first (some spill onto global lanes), then
        # cross-module and instrument nets that need those lanes
        before, _ = _random_modular_edit(spec, rng, "MMMML")
        after, cands = _random_modular_edit(spec, rng, rng.choice(["MMLXI", "XXXIL", "XXIM"]), 26)
        names = {n.name for n in after}
        keep = [n for n in before if n.name not in names and rng.random() < 0.5]
        # nets in "keep" may reuse a pin of "after": drop those, a pin carries one net
        pins = {tuple(ep) for n in after for ep in n.endpoints}
        keep = [n for n in keep if not any(tuple(ep) in pins for ep in n.endpoints)]
        cands.update(_lanes_of(spec, keep))
        first = router.route(before, {})
        final = keep + after
        rng.shuffle(final)
        res = router.route(final, {}, previous=first)
        assert res.success == _assignment_exists(final, cands), res.failed_nets
        if res.success and not first_pass_only.route(final, {}, previous=first).success:
            rescued += 1
    assert rescued > 0  # the edits do hit the case the first pass alone gets wrong


def _lanes_of(spec, nets):
    """Lanes of nets built by ``_random_modular_edit``, recomputed from their endpoints."""
    glob = list(spec.global_analog_lanes)
    out = {}
    for n in nets:
        mods = {spec.bays[b].module for b, _ in n.endpoints if b in spec.bays}
        m = next(iter(mods))
        lanes = spec.module_lanes(m)
        if n.name[0] == "M":
            out[n.name] = lanes["BRIDGE"] + glob
        elif n.name[0] == "L":
            out[n.name] = lanes["ABUS"] + lanes["BRIDGE"] + glob
        else:
            out[n.name] = glob
    return out


# --------------------------------------------------------------------------- global-lane budget (Clos check)

@pytest.mark.parametrize("profile", [PROFILE_TESSERA24_MODULAR, PROFILE_TESSERA24_A4])
def test_global_lane_budget(profile):
    spec = build_board_spec(profile)
    b = global_lane_budget(spec)["analog"]
    assert b["lanes"] == spec.global_lanes.num_abus
    assert b["full_access"] and b["nonblocking_up_to"] == b["lanes"]
    assert b["board_endpoints"] == len(spec.scope_channels) + len(spec.awg_channels) + 1
    assert set(b["endpoints_per_module"]) == {str(m) for m in range(spec.num_modules)}
    # the lanes are sized for typical designs, not the worst case (that would take Clos-sized counts)
    assert b["lanes"] < b["worst_case_nets"] < b["clos_strict_lanes"]
    assert global_lane_budget(build_board_spec(PROFILE_TESSERA24))["analog"] == {"lanes": 0}


def test_global_lanes_are_nonblocking_up_to_the_lane_count():
    """Any nets that need a global lane, up to the lane count, route in any order next to local nets;
    one more names the lanes it competes for."""
    spec = build_board_spec(PROFILE_TESSERA24_MODULAR)
    n_lanes = global_lane_budget(spec)["analog"]["nonblocking_up_to"]
    rng = random.Random(16)
    for trial in range(40):
        free = {m: [(b, p) for b in spec.bays if spec.bays[b].zone == "ANALOG" and spec.bays[b].module == m
                    for p in spec.bays[b].analog_pins] for m in range(spec.num_modules)}
        for pool in free.values():
            rng.shuffle(pool)
        insts = list(spec.scope_channels) + list(spec.awg_channels) + ["DMM_SMU"]
        need = n_lanes + (1 if trial % 4 == 0 else 0)
        nets = []
        for i in range(need):
            m, m2 = rng.sample(range(spec.num_modules), 2)
            if insts and rng.random() < 0.3:
                nets.append(LogicalNet(f"I{i}", [free[m].pop(), (insts.pop(), "IN")]))
            else:
                nets.append(LogicalNet(f"X{i}", [free[m].pop(), free[m2].pop()]))
        for i in range(6):
            m = rng.randrange(spec.num_modules)
            nets.append(LogicalNet(f"L{i}", [free[m].pop(), free[m].pop()]))
        rng.shuffle(nets)
        res = AutoRouter(spec).route(nets, {})
        if need <= n_lanes:
            assert res.success, res.failed_nets
            assert global_lane_demand(spec, res)["analog"] == need
        else:
            assert len(res.failed_nets) == 1
            assert f"compete for {n_lanes} lane(s)" in res.failed_nets[0][1]
