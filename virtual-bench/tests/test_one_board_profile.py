"""ADR-004 option A' (one A4 board, module-style wiring): the tessera-24-a4 profile."""

from pathlib import Path

from virtual_bench.router import AutoRouter, LogicalNet
from virtual_bench.spec import (
    A4_LANES,
    A4_MODULE_PITCH_MM,
    BOARD_PROFILES,
    PROFILE_TESSERA24_A4,
    PROFILE_TESSERA24_MODULAR,
    TILE_LIBRARY,
    build_board_spec,
)


def test_a4_profile_is_registered_and_matches_the_modular_fabric():
    a4 = build_board_spec(PROFILE_TESSERA24_A4)
    mod = build_board_spec(PROFILE_TESSERA24_MODULAR)
    assert PROFILE_TESSERA24_A4 in BOARD_PROFILES
    assert a4.profile_id == PROFILE_TESSERA24_A4 and a4.fabric == "hierarchical"
    assert sorted(a4.bays) == sorted(mod.bays)
    # Same electrical fabric; only the connector and the lane geometry differ.
    assert a4.ch446q_ic_count() == mod.ch446q_ic_count()
    assert a4.adg1414_ic_count() == mod.adg1414_ic_count()
    lanes = a4.global_lanes
    assert lanes is A4_LANES
    assert lanes.connector_c_pf == lanes.connector_r_ohm == lanes.connector_l_nh == 0.0
    assert lanes.trace_c_pf(3) < mod.global_lanes.trace_c_pf(3)


def test_a4_bays_sit_at_the_a4_module_pitch_and_fit_the_board():
    a4 = build_board_spec(PROFILE_TESSERA24_A4)
    assert abs((a4.bays["A3"].x_mm - a4.bays["A0"].x_mm) - A4_MODULE_PITCH_MM) < 1e-9
    xs = [b.x_mm for b in a4.bays.values()]
    # 76 mm of bay span per module region + 2 pitches must fit inside A4's 297 mm with edge keep-outs
    assert max(xs) - min(xs) + 30.0 <= 297.0 - 12.0


def test_cross_module_net_is_lighter_on_one_board_than_on_the_backplane():
    tiles = {b: TILE_LIBRARY["OPA172_OPAMP"] for b in ("A0", "A6")}
    nets = [LogicalNet("cross", [("A0", 1), ("A6", 3)])]
    a4 = AutoRouter(build_board_spec(PROFILE_TESSERA24_A4)).route(nets, tiles)
    mod = AutoRouter(build_board_spec(PROFILE_TESSERA24_MODULAR)).route(nets, tiles)
    assert a4.success and mod.success
    assert a4.allocations[0].c_total_pf < mod.allocations[0].c_total_pf
