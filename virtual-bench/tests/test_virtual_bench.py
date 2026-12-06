"""Automated pytest suite verifying P0.1 spec/router, P0.2 ERC/VirtualBench, presets, ngspice, co-sim/fuzzer, and RTL."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from virtual_bench.bench_api import VirtualBench, run_agent_session_demo
from virtual_bench.erc import BoardState, run_erc
from virtual_bench.fuzzer import characterize_and_cosim, run_adaptive_fuzzer
from virtual_bench.router import (
    AutoRouter,
    LogicalNet,
    RouteAllocation,
    benchmark_bus_sizing,
    parse_endpoint,
)
from virtual_bench.spec import (
    BoardSpec,
    PinDef,
    SWITCH_MODELS,
    TILE_LIBRARY,
    TileDef,
    ZONE_ALLOWED_RAILS,
    ZONE_VOLTAGE_LIMITS,
    build_default_board_spec,
    export_tile_library_json,
    normalize_rail_name,
)
from virtual_bench.spice_sim import (
    sim_i2c_switch_comparison,
    sim_opamp_matrix_parasitics,
    sim_psrr_ripple_replay,
)

ROOT = Path(__file__).resolve().parents[1]


def _make_custom_tile(
    part_id: str,
    zone: str = "ANALOG",
    v_min: float = 3.0,
    v_max: float = 12.0,
    power_pads: tuple = ("VPOS", "GND"),
    pins: dict | None = None,
) -> TileDef:
    return TileDef(
        part_id=part_id,
        tile_type="1U-Small-IC",
        part_name=f"Synthetic {part_id}",
        preferred_zone=zone,  # type: ignore[arg-type]
        v_supply_min=v_min,
        v_supply_max=v_max,
        pins=pins or {},
        apriltag_id=999,
        power_pads=power_pads,
    )


# ---------------------------------------------------------------------------
# Phase 0.1 (#5): Spec, Tile Schema, Switch Models, Router & Monte Carlo Tests
# ---------------------------------------------------------------------------

def test_tile_library_and_json_export():
    assert len(TILE_LIBRARY) >= 12
    raw = export_tile_library_json()
    assert "OPA172_OPAMP" in raw and "BME280_I2C" in raw

    # Round-trip TileDef.from_dict() across the entire TILE_LIBRARY
    parsed = json.loads(raw)
    for part_id, payload in parsed.items():
        restored = TileDef.from_dict(payload)
        orig = TILE_LIBRARY[part_id]
        assert restored == orig


def test_p01_dedicated_power_pads_and_power_contact():
    spec = build_default_board_spec()
    assert len(BoardSpec().bays) == 8  # Default BoardSpec is non-empty

    # Dedicated bay power pads & zero per-pin clamp FETs in Rev-1
    for bid, bay in spec.bays.items():
        assert len(bay.power_pads) >= 2
        assert bay.rail_clamp_pins == []
        assert bay.ina219_addr is not None

    # Zero PWR_POS/PWR_NEG/PWR_GND pins on Digital/Analog signal pins P1-P8
    for part_id, tile in TILE_LIBRARY.items():
        if tile.preferred_zone in {"DIGITAL", "ANALOG"}:
            for pnum, pdef in tile.pins.items():
                assert pdef.role not in {"PWR_POS", "PWR_NEG", "PWR_GND"}, (
                    f"{part_id}.P{pnum} must not burn signal pin on IC power rail"
                )
        if tile.v_supply_min > 0:
            assert len(tile.power_pads) >= 2
            assert tile.required_rails == tile.power_pads

    assert TILE_LIBRARY["OPA172_OPAMP"].supports_negative_rail is True
    assert TILE_LIBRARY["LM358_DUAL_OPAMP"].supports_negative_rail is False
    assert TILE_LIBRARY["OPA172_OPAMP"].v_supply_max == 24.0

    # POWER_CONTACT (5A / 40V) exists and is used on Power Zone relay pins
    assert "POWER_CONTACT" in SWITCH_MODELS
    pc = SWITCH_MODELS["POWER_CONTACT"]
    assert pc.i_max >= 5.0 and pc.v_max >= 40.0 and pc.v_min <= -40.0
    assert pc.l_nh > 0.0

    # Canonical rail aliases & normalization
    assert normalize_rail_name("VDD_BAY", "DIGITAL") == "VDD_DIG"
    assert normalize_rail_name("VCC", "DIGITAL") == "VDD_DIG"
    assert normalize_rail_name("VCC", "ANALOG") == "VPOS"
    assert normalize_rail_name("VCC", "POWER") == "VIN_PWR"
    assert normalize_rail_name("MYSTERY_RAIL", "DIGITAL") == "MYSTERY_RAIL"
    assert ZONE_VOLTAGE_LIMITS["DIGITAL"] == (-0.3, 3.6)
    assert ZONE_ALLOWED_RAILS["POWER"] == ("VIN_PWR", "VOUT_PWR", "PGND", "LOAD_BUS")


def test_p01_crosspoint_switch_count_and_ch446q_ics():
    spec_12_3 = build_default_board_spec(num_analog_buses=12, bridge_pins_per_digital_bay=3)
    # 3 analog bays (24 pins) + 2 RC blocks (4 pins) + 4 scope + 2 AWG = 34 full-plane ports * 16 buses = 544
    # Non-analog bridge pins: 3 digital bays * 3 + 2 power bays * 2 = 13 pins * 4 bridge = 52
    # Exact total = 596 (no double-counting of analog pins!)
    assert spec_12_3.total_crosspoint_switches() == 596
    assert spec_12_3.ch446q_ic_count() == 6

    spec_14_3 = build_default_board_spec(num_analog_buses=14, bridge_pins_per_digital_bay=3)
    assert spec_14_3.ch446q_ic_count() > spec_12_3.ch446q_ic_count()


def test_p01_router_exclusivity_power_rails_eload_and_parasitics():
    spec = build_default_board_spec()
    router = AutoRouter(spec)

    # 1. Non-bay RC_BANK and INST exclusivity (prevents silent net-to-net shorts)
    for shared_ep in [("RC0", "T1"), ("AWG1", "OUT"), ("SCOPE_CH1", "IN"), ("DMM_SMU", "IN")]:
        res = router.route(
            [
                LogicalNet("N1", [("A0", 2), shared_ep]),
                LogicalNet("N2", [("A0", 3), shared_ep]),
            ],
            {"A0": TILE_LIBRARY["OPA172_OPAMP"]},
        )
        assert not res.success
        assert len(res.failed_nets) == 1
        assert "Endpoint conflict" in res.failed_nets[0][1]

    # LOGIC_ANALYZER exclusivity
    la_res = router.route(
        [
            LogicalNet("LA1", [("D0", 3), ("LOGIC_ANALYZER", "IN")]),
            LogicalNet("LA2", [("D0", 4), ("LOGIC_ANALYZER", "IN")]),
        ],
        {"D0": TILE_LIBRARY["RP2040_XIAO"]},
    )
    assert not la_res.success
    assert "Endpoint conflict" in la_res.failed_nets[0][1]

    # 2. ELOAD has zero CH446Q edges to ABUS and is prioritized over generic power nets
    for bus in spec.analog_buses:
        assert not router.base_graph.has_edge("ELOAD", bus)

    pwr_tiles = {"P0": TILE_LIBRARY["TPS5430_BUCK"], "P1": TILE_LIBRARY["SHUNT_100MOHM"]}
    pwr_nets = [
        LogicalNet("VIN_FEED", [("P0", 1), ("VIN_PWR", "RAIL")], est_current_ma=2500.0, max_voltage_v=12.0),
        LogicalNet("PGND_RET", [("P0", 3), ("P1", 3), ("PGND", "RAIL")], est_current_ma=2500.0, max_voltage_v=0.0),
        LogicalNet("SW_LINK", [("P0", 2), ("P1", 1)], est_current_ma=2500.0, max_voltage_v=12.0),
        LogicalNet("TO_LOAD", [("P1", 2), ("ELOAD", "IN")], est_current_ma=2500.0, max_voltage_v=5.0),
        LogicalNet("VOUT_SCOPE", [("P0", 4), ("SCOPE_CH2", "IN")], est_current_ma=50.0, max_voltage_v=24.0),
    ]
    pwr_res = router.route(pwr_nets, pwr_tiles)
    assert pwr_res.success, f"Power-bay rail + ELOAD routing failed: {pwr_res.failed_nets}"

    by_name = {a.net_name: a for a in pwr_res.allocations}
    assert by_name["VIN_FEED"].resource == "PWR_VIN_BUS"
    assert "POWER_CONTACT" in by_name["VIN_FEED"].switches_used
    assert "POWER_RELAY" in by_name["VIN_FEED"].switches_used
    assert by_name["PGND_RET"].resource == "PWR_PGND_BUS"
    assert by_name["TO_LOAD"].resource in {"PWR_LOAD_BUS", "PWR_VOUT_BUS"}
    assert by_name["SW_LINK"].resource.startswith("PWR_AUX_BUS")
    assert by_name["VOUT_SCOPE"].switches_used == ["POWER_CONTACT", "POWER_RELAY"]

    # 3. RouteAllocation R/C/L/branches and JSON to_dict()
    for alloc in pwr_res.allocations:
        assert alloc.r_series_ohm > 0.0
        assert alloc.c_total_pf > 0.0
        assert alloc.l_series_nh > 0.0
        assert len(alloc.branches) >= 1
        d = alloc.to_dict()
        assert "l_series_nh" in d and "branches" in d
        assert json.dumps(d)
    assert json.dumps(pwr_res.to_dict())

    # 4. Reject unknown net_class and <2 distinct endpoints
    bad_res = router.route(
        [
            LogicalNet("BAD_CLASS", [("A0", 2), ("A0", 3)], net_class="BOGUS_CLASS"),  # type: ignore[arg-type]
            LogicalNet("TOO_SHORT", [("A0", 2), ("A0", 2)]),
        ],
        {"A0": TILE_LIBRARY["OPA172_OPAMP"]},
    )
    assert not bad_res.success
    assert len(bad_res.failed_nets) == 2

    # 5. parse_endpoint handles numeric string ports cleanly
    pe_str = parse_endpoint(("D1", "1"), spec)
    pe_int = parse_endpoint(("D1", 1), spec)
    assert pe_str.kind == "BAY_PIN" and pe_str.node_id == "D1.P1"
    assert pe_str.bay_id == pe_int.bay_id and pe_str.pin_num == pe_int.pin_num
    assert parse_endpoint(("NO_SUCH_BAY", 1), spec).kind == "UNKNOWN"


def test_router_and_bus_sizing_benchmark():
    bench = benchmark_bus_sizing(
        analog_bus_counts=(4, 12, 16),
        bridge_pin_counts=(0, 2, 3, 4),
        trials_per_circuit=10,
    )
    grid = {(r["num_analog_buses"], r["bridge_pins_per_digital_bay"]): r["success_rate_pct"] for r in bench["grid"]}
    # 0 bridge pins or 4 analog buses should severely underperform 12 buses + 3 bridge pins
    assert grid[(16, 2)] > grid[(4, 2)]
    assert grid[(12, 2)] > grid[(12, 0)]
    assert grid[(12, 3)] > grid[(12, 2)]
    assert grid[(12, 3)] >= 95.0
    assert grid[(16, 4)] == 100.0
    # Verify true randomized Monte Carlo variance (not zero-variance deterministic repeats)
    assert any(r["templates_with_variance"] > 0 for r in bench["grid"])
    # Verify exact switch count and CH446Q IC counts are reported
    row_12_3 = next(
        r for r in bench["grid"] if r["num_analog_buses"] == 12 and r["bridge_pins_per_digital_bay"] == 3
    )
    assert row_12_3["total_crosspoint_switches"] == 596
    assert row_12_3["ch446q_ics"] == 6
    assert bench["zero_silent_net_drops_verified"] is True


# ---------------------------------------------------------------------------
# Phase 0.2 (#6): 100% ERC Error & Warning Coverage + Adversarial Bypasses
# ---------------------------------------------------------------------------

def test_erc_guardrails():
    spec = build_default_board_spec()

    # 1. Overvoltage rail on 3.6V BME280 (legacy VDD_BAY alias still normalized)
    r1 = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D1": TILE_LIBRARY["BME280_I2C"]},
            bay_rails={"D1": {"VDD_BAY": 12.0}},
            nets=[],
        )
    )
    assert not r1.passed
    assert any(e.code == "OVERVOLTAGE_RAIL" for e in r1.errors)
    assert any(e.code == "ZONE_VOLTAGE_LIMIT" for e in r1.errors)

    # 2. Rail-to-GND short
    r2 = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"]},
            bay_rails={"D0": {"VDD_DIG": 3.3}},
            nets=[LogicalNet("BAD_SHORT", [("VDD_DIG", "RAIL"), ("GND", "RAIL")])],
        )
    )
    assert not r2.passed
    assert any(e.code == "RAIL_TO_GND_SHORT" for e in r2.errors)

    # 3. Crosspoint >25mA overcurrent
    router = AutoRouter(spec)
    nets = [LogicalNet("HIGH_I", [("A0", 6), ("A1", 1)], est_current_ma=500.0, max_voltage_v=5.0)]
    routes = router.route(nets, {"A0": TILE_LIBRARY["OPA172_OPAMP"], "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"]})
    r3 = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": TILE_LIBRARY["OPA172_OPAMP"], "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"]},
            bay_rails={"A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0}},
            nets=nets,
            routes=routes.allocations,
        )
    )
    assert not r3.passed
    assert any(e.code == "CROSSPOINT_OVERCURRENT" for e in r3.errors)

    # 4. Digital multi-driver contention
    r4 = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"], "D1": TILE_LIBRARY["MCP3202_SPI_ADC"]},
            bay_rails={"D0": {"VDD_DIG": 3.3}, "D1": {"VDD_DIG": 3.3}},
            nets=[LogicalNet("CONTEND", [("D0", 3), ("D1", 4)])],
        )
    )
    assert not r4.passed
    assert any(e.code == "DIG_MULTI_DRIVER" for e in r4.errors)


def test_erc_bay_rail_and_zone_validation():
    spec = build_default_board_spec()

    # UNKNOWN_BAY (both seated_tiles and bay_rails)
    r_unk_bay = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"Z9": TILE_LIBRARY["BME280_I2C"]},
            bay_rails={"Z8": {"VDD_DIG": 3.3}},
        )
    )
    assert sum(1 for e in r_unk_bay.errors if e.code == "UNKNOWN_BAY") == 2

    # WRONG_ZONE_POWER and SUBOPTIMAL_ZONE (warning)
    r_zones = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={
                "D0": TILE_LIBRARY["TPS5430_BUCK"],
                "A0": TILE_LIBRARY["BME280_I2C"],
            },
            bay_rails={"A0": {"VPOS": 3.3, "GND": 0.0}},
        )
    )
    assert any(e.code == "WRONG_ZONE_POWER" for e in r_zones.errors)
    assert any(w.code == "SUBOPTIMAL_ZONE" for w in r_zones.warnings)

    # Empty bay rail checks: DIGITAL 3.6V ceiling, ANALOG ±12V, POWER ±40V, UNKNOWN_RAIL, INVALID_ZONE_RAIL, NONZERO_GND
    r_empty = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={},
            bay_rails={
                "D2": {"VDD_DIG": 5.0, "VNEG": -5.0, "MYSTERY": 1.0, "GND": 0.5},
                "A2": {"VPOS": 15.0, "VNEG": -15.0},
                "P1": {"VIN_PWR": 45.0},
            },
        )
    )
    codes = {e.code for e in r_empty.errors}
    assert {
        "ZONE_VOLTAGE_LIMIT",
        "INVALID_ZONE_RAIL",
        "UNKNOWN_RAIL",
        "NONZERO_GND",
        "CROSSPOINT_HEADROOM",
        "CROSSPOINT_VNEG_LIMIT",
    }.issubset(codes)

    # Seated 5.5V-rated ADS1115 in DIGITAL bay still blocked at 5.0V by 3.6V Digital zone ceiling
    r_dig_ceil = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D1": TILE_LIBRARY["ADS1115_ADC"]},
            bay_rails={"D1": {"VDD_DIG": 5.0, "GND": 0.0}},
        )
    )
    assert not r_dig_ceil.passed
    assert any(e.code == "ZONE_VOLTAGE_LIMIT" for e in r_dig_ceil.errors)

    # RAIL_POLARITY_ERROR: negative voltage on positive rail, positive voltage on VNEG
    r_pol = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"], "A0": TILE_LIBRARY["OPA172_OPAMP"]},
            bay_rails={
                "D0": {"VDD_DIG": -3.3},
                "A0": {"VPOS": 5.0, "VNEG": 5.0},
            },
        )
    )
    pol_errs = [e for e in r_pol.errors if e.code == "RAIL_POLARITY_ERROR"]
    assert len(pol_errs) == 2

    # Power-zone rails (VIN_PWR / VOUT_PWR) checked against tile.v_supply_max / v_supply_min
    r_pwr_ovp = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"P0": TILE_LIBRARY["TPS5430_BUCK"]},
            bay_rails={"P0": {"VIN_PWR": 38.0, "VOUT_PWR": 38.0, "PGND": 0.0}},
        )
    )
    ovp_errs = [e for e in r_pwr_ovp.errors if e.code == "OVERVOLTAGE_RAIL"]
    assert len(ovp_errs) == 2

    r_pwr_uvp = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"P0": TILE_LIBRARY["TPS5430_BUCK"]},
            bay_rails={"P0": {"VIN_PWR": 4.0, "PGND": 0.0}},
        )
    )
    assert r_pwr_uvp.passed
    assert any(w.code == "UNDERVOLTAGE_RAIL" for w in r_pwr_uvp.warnings)

    # Dual-supply UNDERVOLTAGE_RAIL vs valid symmetric span
    r_dual_ok = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": TILE_LIBRARY["OPA172_OPAMP"]},
            bay_rails={"A0": {"VPOS": 3.0, "VNEG": -3.0, "GND": 0.0}},
        )
    )
    assert r_dual_ok.passed and not r_dual_ok.warnings

    r_dual_low = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": TILE_LIBRARY["OPA172_OPAMP"]},
            bay_rails={"A0": {"VPOS": 2.0, "VNEG": -1.0, "GND": 0.0}},
        )
    )
    assert any(w.code == "UNDERVOLTAGE_RAIL" for w in r_dual_low.warnings)

    # SUPPLY_SPAN_EXCEEDED on dual-supply tile (VPOS - VNEG > v_supply_max)
    dual_15v = _make_custom_tile("DUAL_15V", zone="ANALOG", v_min=4.0, v_max=15.0, power_pads=("VPOS", "VNEG", "GND"))
    r_span = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": dual_15v},
            bay_rails={"A0": {"VPOS": 10.0, "VNEG": -10.0}},
        )
    )
    assert any(e.code == "SUPPLY_SPAN_EXCEEDED" for e in r_span.errors)

    # NEGATIVE_RAIL_UNSUPPORTED on single-supply tile
    r_neg = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": TILE_LIBRARY["LM358_DUAL_OPAMP"]},
            bay_rails={"A0": {"VPOS": 5.0, "VNEG": -5.0}},
        )
    )
    assert any(e.code == "NEGATIVE_RAIL_UNSUPPORTED" for e in r_neg.errors)

    # NON_FINITE_VALUE (NaN / Inf) on bay_rails and LogicalNet + INVALID_VOLTAGE_RANGE + INVALID_CURRENT
    r_nan = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"]},
            bay_rails={"D0": {"VDD_DIG": float("nan"), "GND": float("inf")}},
            nets=[
                LogicalNet("NAN_NET", [("D0", 1), ("D0", 2)], max_voltage_v=float("nan")),
                LogicalNet("INV_RANGE", [("D0", 3), ("D0", 4)], min_voltage_v=3.3, max_voltage_v=0.0, est_current_ma=-2.0),
            ],
        )
    )
    nan_codes = {e.code for e in r_nan.errors}
    assert {"NON_FINITE_VALUE", "INVALID_VOLTAGE_RANGE", "INVALID_CURRENT"}.issubset(nan_codes)


def test_erc_adversarial_bypasses_esd_backpower_and_shorts():
    spec = build_default_board_spec()

    # 1. JSON string-port bypass CLOSED: ("D1", "1") MUST be checked as pin P1
    r_str_port = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"], "D1": TILE_LIBRARY["BME280_I2C"]},
            bay_rails={"D0": {"VDD_DIG": 3.3}, "D1": {"VDD_DIG": 3.3}},
            nets=[LogicalNet("JSON_OVP", [("D0", "1"), ("D1", "1")], max_voltage_v=5.0)],
        )
    )
    assert not r_str_port.passed
    assert any(e.code == "PIN_OVERVOLTAGE" and e.bay_id == "D1" for e in r_str_port.errors)

    # 2. UNKNOWN_ENDPOINT, EMPTY_BAY_NET, INVALID_PIN
    r_ep = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"]},
            bay_rails={"D0": {"VDD_DIG": 3.3}},
            nets=[
                LogicalNet("BAD_EP", [("GHOST_TARGET", "1"), ("D0", "BAD_PORT")]),
                LogicalNet("EMPTY_BAY", [("D0", 1), ("D2", 1)], max_voltage_v=3.3),
                LogicalNet("BAD_PIN", [("D0", 1), ("D0", 99)], max_voltage_v=3.3),
            ],
        )
    )
    ep_codes = {e.code for e in r_ep.errors}
    assert {"UNKNOWN_ENDPOINT", "EMPTY_BAY_NET", "INVALID_PIN"}.issubset(ep_codes)

    # 3. Derived voltage envelope catches lying LogicalNet (OPA172 ±12V driving 3.3V RP2040 ADC0!)
    r_env = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"], "A0": TILE_LIBRARY["OPA172_OPAMP"]},
            bay_rails={
                "D0": {"VDD_DIG": 3.3, "GND": 0.0},
                "A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0},
            },
            # Caller falsely claims 0..3.3V, but A0.P6 (ANALOG_OUT) is powered by ±12V!
            nets=[LogicalNet("LYING_NET", [("A0", 6), ("D0", 7)], max_voltage_v=3.3, min_voltage_v=0.0)],
        )
    )
    assert not r_env.passed
    assert any(e.code == "PIN_OVERVOLTAGE" and e.bay_id == "D0" for e in r_env.errors)
    assert any(e.code == "PIN_ESD_OVERVOLTAGE" and e.bay_id == "D0" for e in r_env.errors)

    # 4. Active ESD clamp check catches 5.0V on 3.3V-powered ADS1115 (despite 5.5V static max_v!)
    r_esd = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D1": TILE_LIBRARY["ADS1115_ADC"], "A0": TILE_LIBRARY["INA219_CSA"]},
            bay_rails={
                "D1": {"VDD_DIG": 3.3, "GND": 0.0},
                "A0": {"VPOS": 5.0, "GND": 0.0},
            },
            nets=[LogicalNet("CSA_TO_ADC", [("A0", 1), ("D1", 7)], max_voltage_v=3.3)],
        )
    )
    assert not r_esd.passed
    assert any(e.code == "PIN_ESD_OVERVOLTAGE" and e.bay_id == "D1" for e in r_esd.errors)

    # 5. overvoltage_tolerant=True on INA219_CSA P3/P4 does NOT false-positive at 5.5V when VPOS=3.3V
    r_ovt = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": TILE_LIBRARY["INA219_CSA"], "P1": TILE_LIBRARY["SHUNT_100MOHM"]},
            bay_rails={"A0": {"VPOS": 3.3, "GND": 0.0}, "P1": {"PGND": 0.0}},
            nets=[LogicalNet("SHUNT_SENSE", [("P1", 5), ("A0", 3)], max_voltage_v=5.5)],
        )
    )
    assert r_ovt.passed, f"Expected clean ERC for overvoltage-tolerant pin: {r_ovt.summary()}"

    # 6. BACKPOWER_UNPOWERED_TILE when active tile has no supply rail, while passive tile passes
    r_bp = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"], "D1": TILE_LIBRARY["BME280_I2C"]},
            bay_rails={"D0": {"VDD_DIG": 3.3, "GND": 0.0}},  # D1 unpowered!
            nets=[LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], max_voltage_v=3.3)],
        )
    )
    assert not r_bp.passed
    assert any(e.code == "BACKPOWER_UNPOWERED_TILE" and e.bay_id == "D1" for e in r_bp.errors)

    # 7. ANALOG_MULTI_DRIVER (ANALOG_OUT + ANALOG_OUT, ANALOG_OUT + AWG, AWG1 + AWG2)
    r_amd = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": TILE_LIBRARY["OPA172_OPAMP"], "A1": TILE_LIBRARY["LM358_DUAL_OPAMP"]},
            bay_rails={
                "A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0},
                "A1": {"VPOS": 12.0, "GND": 0.0},
            },
            nets=[
                LogicalNet("TWO_OPAMPS", [("A0", 6), ("A1", 1)], max_voltage_v=10.0),
                LogicalNet("OPAMP_AND_AWG", [("A1", 7), ("AWG1", "OUT")], max_voltage_v=5.0),
                LogicalNet("TWO_AWGS", [("AWG1", "OUT"), ("AWG2", "OUT")], max_voltage_v=5.0),
            ],
        )
    )
    amd_nets = {e.net_name for e in r_amd.errors if e.code == "ANALOG_MULTI_DRIVER"}
    assert amd_nets == {"TWO_OPAMPS", "OPAMP_AND_AWG", "TWO_AWGS"}

    # 8. Shorts: RAIL_TO_RAIL_SHORT, PIN_RAIL_GND_SHORT, NEG_RAIL_GND_SHORT, POS_NEG_RAIL_SHORT
    pwr_pin_tile = _make_custom_tile(
        "SYNTH_PWR_PINS",
        zone="ANALOG",
        v_min=0.0,
        v_max=12.0,
        power_pads=(),
        pins={
            1: PinDef(1, "VPOS_PIN", "PWR_POS", max_v=12.0),
            2: PinDef(2, "VNEG_PIN", "PWR_NEG", max_v=0.3, min_v=-12.0),
            3: PinDef(3, "GND_PIN", "PWR_GND", max_v=0.3),
        },
    )
    r_shorts = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": pwr_pin_tile},
            bay_rails={"A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0}},
            nets=[
                LogicalNet("R2R", [("VDD_DIG", "RAIL"), ("VPOS", "RAIL")]),
                LogicalNet("POS_GND", [("A0", 1), ("GND", "RAIL")]),
                LogicalNet("NEG_GND", [("A0", 2), ("GND", "RAIL")], max_voltage_v=0.0, min_voltage_v=-12.0),
                LogicalNet("POS_NEG", [("A0", 1), ("A0", 2)], max_voltage_v=12.0, min_voltage_v=-12.0),
            ],
        )
    )
    short_codes = {e.code for e in r_shorts.errors}
    assert {
        "RAIL_TO_RAIL_SHORT",
        "PIN_RAIL_GND_SHORT",
        "NEG_RAIL_GND_SHORT",
        "POS_NEG_RAIL_SHORT",
    }.issubset(short_codes)

    # 9. Endpoint deduplication prevents false DIG_MULTI_DRIVER and duplicate error emissions
    r_dedup = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"], "D1": TILE_LIBRARY["BME280_I2C"]},
            bay_rails={"D0": {"VDD_DIG": 3.3}, "D1": {"VDD_DIG": 3.3}},
            nets=[LogicalNet("DUP_EP", [("D0", 3), ("D0", "3"), ("D1", 3)], max_voltage_v=3.3)],
        )
    )
    assert r_dedup.passed, f"Repeated same DIG_OUT endpoint must not false-trigger: {r_dedup.summary()}"


def test_erc_switches_unrouted_multimode_and_bus_collision():
    spec = build_default_board_spec()
    router = AutoRouter(spec)

    # 1. UNROUTED_NET when board_state.routes is not None
    r_unrouted = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"], "D1": TILE_LIBRARY["BME280_I2C"]},
            bay_rails={"D0": {"VDD_DIG": 3.3}, "D1": {"VDD_DIG": 3.3}},
            nets=[LogicalNet("MISSING_ROUTE", [("D0", 1), ("D1", 1)], max_voltage_v=3.3)],
            routes=[],
        )
    )
    assert any(e.code == "UNROUTED_NET" for e in r_unrouted.errors)

    # 2. Non-CH446Q switch limits (FPGA_IO_BUFFER, CB3Q_FET_BUS, POWER_RELAY) + CROSSPOINT_OVERVOLTAGE
    tiles_sw = {
        "D0": TILE_LIBRARY["RP2040_XIAO"],
        "D1": TILE_LIBRARY["SHT40_I2C"],
        "A0": TILE_LIBRARY["OPA172_OPAMP"],
        "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"],
        "P0": TILE_LIBRARY["TPS5430_BUCK"],
        "P1": TILE_LIBRARY["SHUNT_100MOHM"],
    }
    rails_sw = {
        "D0": {"VDD_DIG": 3.3, "GND": 0.0},
        "D1": {"VDD_DIG": 3.3, "GND": 0.0},
        "A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0},
        "P0": {"VIN_PWR": 12.0, "PGND": 0.0},
        "P1": {"PGND": 0.0},
    }
    nets_sw = [
        LogicalNet("FPGA_OVER_I", [("D0", 3), ("D0", 5)], est_current_ma=30.0, max_voltage_v=3.3),
        LogicalNet("CB3Q_OVER_V", [("D0", 1), ("D1", 1)], est_current_ma=70.0, max_voltage_v=5.5, min_voltage_v=-0.5),
        LogicalNet("CH446Q_OVER_V", [("A0", 6), ("A1", 1)], max_voltage_v=15.0, min_voltage_v=-15.0),
        LogicalNet("PWR_OVER_IV", [("P0", 2), ("P1", 1)], est_current_ma=6000.0, max_voltage_v=45.0),
    ]
    routes_sw = router.route(nets_sw, tiles_sw)
    assert routes_sw.success
    r_sw = run_erc(
        BoardState(
            spec=spec,
            seated_tiles=tiles_sw,
            bay_rails=rails_sw,
            nets=nets_sw,
            routes=routes_sw.allocations,
        )
    )
    sw_errors = {(e.net_name, e.code) for e in r_sw.errors}
    assert ("FPGA_OVER_I", "SWITCH_OVERCURRENT") in sw_errors
    assert ("CB3Q_OVER_V", "SWITCH_OVERCURRENT") in sw_errors
    assert ("CB3Q_OVER_V", "SWITCH_OVERVOLTAGE") in sw_errors
    assert ("CH446Q_OVER_V", "CROSSPOINT_OVERVOLTAGE") in sw_errors
    assert ("PWR_OVER_IV", "SWITCH_OVERCURRENT") in sw_errors
    assert ("PWR_OVER_IV", "SWITCH_OVERVOLTAGE") in sw_errors

    # 3. KCL summed load current across connected pins triggers CROSSPOINT_OVERCURRENT even with low net.est_current_ma
    r_sum_i = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"A0": TILE_LIBRARY["OPA172_OPAMP"], "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"]},
            bay_rails={"A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0}},
            # A0.P6 (ANALOG_OUT, 10mA) driving 6 passive pins @ 5mA each = 30mA > 25mA CH446Q limit!
            nets=[
                LogicalNet(
                    "FANOUT_LOAD",
                    [("A0", 6), ("A1", 1), ("A1", 2), ("A1", 3), ("A1", 4), ("A1", 5), ("A1", 6)],
                    est_current_ma=1.0,
                    max_voltage_v=5.0,
                )
            ],
            routes=[
                RouteAllocation(
                    net_name="FANOUT_LOAD",
                    resolved_class="ANALOG_SIGNAL",
                    resource="ABUS0",
                    buses_allocated=["ABUS0"],
                    switches_used=["POGO_CONTACT", "CH446Q_PASS"],
                    r_series_ohm=130.0,
                    c_total_pf=150.0,
                    t_pd_ns=0.0,
                )
            ],
        )
    )
    assert any(e.code == "CROSSPOINT_OVERCURRENT" for e in r_sum_i.errors)

    # 4. OD_PUSHPULL_CONFLICT, OD_ON_FPGA_PUSHPULL, ANALOG_ON_FPGA, and BUS_COLLISION
    r_fpga_bad = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={
                "D0": TILE_LIBRARY["RP2040_XIAO"],
                "D1": TILE_LIBRARY["SHT40_I2C"],
                "D2": TILE_LIBRARY["ADS1115_ADC"],
            },
            bay_rails={"D0": {"VDD_DIG": 3.3}, "D1": {"VDD_DIG": 3.3}, "D2": {"VDD_DIG": 3.3}},
            nets=[
                LogicalNet("BAD_OD_PP", [("D0", 3), ("D1", 1)], max_voltage_v=3.3),
                LogicalNet("BAD_ANA_FPGA", [("D0", 4), ("D2", 7)], max_voltage_v=3.3),
            ],
            routes=[
                RouteAllocation("BAD_OD_PP", "DIGITAL_PUSH_PULL", "FPGA_CROSSBAR", ["FPGA_NET_1"], ["POGO_CONTACT", "FPGA_IO_BUFFER"], 100.0, 10.0, 5.0),
                RouteAllocation("BAD_ANA_FPGA", "DIGITAL_PUSH_PULL", "FPGA_CROSSBAR", ["FPGA_NET_2"], ["POGO_CONTACT", "FPGA_IO_BUFFER"], 100.0, 10.0, 5.0),
                RouteAllocation("COLLIDE_A", "ANALOG_SIGNAL", "ABUS0", ["ABUS0"], ["CH446Q_PASS"], 130.0, 44.0, 0.0),
                RouteAllocation("COLLIDE_B", "ANALOG_SIGNAL", "ABUS0", ["ABUS0"], ["CH446Q_PASS"], 130.0, 44.0, 0.0),
            ],
        )
    )
    bad_codes = {e.code for e in r_fpga_bad.errors}
    assert {
        "OD_PUSHPULL_CONFLICT",
        "OD_ON_FPGA_PUSHPULL",
        "ANALOG_ON_FPGA",
        "BUS_COLLISION",
    }.issubset(bad_codes)

    # 5. Multi-mode pins (BME280 SPI + RP2040.P8 GPIO) produce ZERO false positives on FPGA_CROSSBAR
    mm_tiles = {"D0": TILE_LIBRARY["RP2040_XIAO"], "D1": TILE_LIBRARY["BME280_I2C"]}
    mm_rails = {"D0": {"VDD_DIG": 3.3, "GND": 0.0}, "D1": {"VDD_DIG": 3.3, "GND": 0.0}}
    mm_nets = [
        LogicalNet("SPI_SCK", [("D0", 3), ("D1", 2)], max_voltage_v=3.3),  # BME280.P2 allows DIG_IN
        LogicalNet("SPI_MOSI", [("D0", 4), ("D1", 1)], max_voltage_v=3.3),  # BME280.P1 allows DIG_IN/DIG_IO
        LogicalNet("SPI_CS", [("D0", 8), ("D1", 3)], max_voltage_v=3.3),  # RP2040.P8 allows DIG_OUT/DIG_IO
    ]
    mm_routes = router.route(mm_nets, mm_tiles)
    assert mm_routes.success, f"Multi-mode routing failed: {mm_routes.failed_nets}"
    assert all(a.resource == "FPGA_CROSSBAR" for a in mm_routes.allocations)
    r_mm = run_erc(
        BoardState(
            spec=spec,
            seated_tiles=mm_tiles,
            bay_rails=mm_rails,
            nets=mm_nets,
            routes=mm_routes.allocations,
        )
    )
    assert r_mm.passed, f"Multi-mode pins should not false-positive: {r_mm.summary()}"


# ---------------------------------------------------------------------------
# Phase 0.2 (#6): VirtualBench State-Machine Hardening Tests
# ---------------------------------------------------------------------------

def test_virtual_bench_state_machine_and_interlocks():
    bench = VirtualBench()
    bench.place_tile("D0", "RP2040_XIAO")
    bench.place_tile("D1", "BME280_I2C")
    bench.set_rail("D0", "VDD_DIG", 3.3)
    bench.set_rail("D0", "GND", 0.0)
    bench.set_rail("D1", "VDD_DIG", 3.3)
    bench.set_rail("D1", "GND", 0.0)

    # Deep-copy isolation in connect_net()
    external_net = LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], max_voltage_v=3.3)
    bench.connect_net(external_net)
    external_net.endpoints.append(("D0", 8))
    external_net.max_voltage_v = 99.0
    assert len(bench.nets[0].endpoints) == 2
    assert bench.nets[0].max_voltage_v == 3.3

    # Route and verify stale routing + stale bay rails are cleared on place_tile() swap
    bench.route_all()
    assert bench.last_routing is not None and bench.last_routing.success
    assert "D1" in bench.bay_rails

    bench.place_tile("D1", "SHT40_I2C")
    assert bench.last_routing is None
    assert "D1" not in bench.bay_rails

    # Re-power D1 and energize
    bench.set_rail("D1", "VDD_DIG", 3.3)
    bench.set_rail("D1", "GND", 0.0)
    en = bench.energize()
    assert en["energized"] is True
    assert bench.power_enabled is True

    # Hot mutations MUST raise RuntimeError while energized
    with pytest.raises(RuntimeError):
        bench.place_tile("D2", "BME280_I2C")
    with pytest.raises(RuntimeError):
        bench.set_rail("D0", "VDD_DIG", 1.8)
    with pytest.raises(RuntimeError):
        bench.connect_net(LogicalNet("I2C_SCL", [("D0", 2), ("D1", 2)], max_voltage_v=3.3))
    with pytest.raises(RuntimeError):
        bench.route_all()

    # de_energize() disarms power and unlocks mutations
    de = bench.de_energize()
    assert de["energized"] is False and de["was_energized"] is True
    assert bench.power_enabled is False
    bench.connect_net(LogicalNet("I2C_SCL", [("D0", 2), ("D1", 2)], max_voltage_v=3.3))
    assert bench.energize()["energized"] is True

    # estop() disarms power and unlocks mutations
    es = bench.estop(reason="thermal_limit")
    assert es["energized"] is False
    assert es["estop_triggered"] is True
    assert es["reason"] == "thermal_limit"
    assert bench.power_enabled is False

    # Routing failure blocks energize()
    bench.connect_net(LogicalNet("CONFLICT_PIN", [("D0", 1), ("D0", 8)], max_voltage_v=3.3))
    failed_en = bench.energize()
    assert failed_en["energized"] is False
    assert failed_en["routing_success"] is False
    assert bench.power_enabled is False


def test_agent_session_demo():
    demo = run_agent_session_demo()
    assert demo["attempt_1_blocked"]["energized"] is False
    assert demo["attempt_2_energized"]["energized"] is True
    assert demo["de_energized"]["energized"] is False
    assert json.dumps(demo)


def test_run_all_experiments_presets():
    script_path = ROOT / "scripts" / "run_all_experiments.py"
    spec_mod = importlib.util.spec_from_file_location("run_all_experiments", script_path)
    assert spec_mod is not None and spec_mod.loader is not None
    mod = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(mod)

    presets = mod.build_preset_board_scenarios()
    assert json.dumps(presets)

    # Healthy presets must route cleanly and pass hardened ERC with zero errors
    for healthy_key in ("mixed_sensor_amp", "closed_loop_buck"):
        p = presets[healthy_key]
        assert p["routing_success"] is True, f"{healthy_key} failed routing: {p['failed_nets']}"
        assert p["erc_passed"] is True, f"{healthy_key} failed ERC: {p['erc_errors']}"

    # Fault presets must trigger their intended ERC blocks
    assert presets["fault_overvoltage"]["erc_passed"] is False
    assert any(e["code"] == "OVERVOLTAGE_RAIL" for e in presets["fault_overvoltage"]["erc_errors"])

    assert presets["fault_crosspoint_current"]["erc_passed"] is False
    assert any(e["code"] == "CROSSPOINT_OVERCURRENT" for e in presets["fault_crosspoint_current"]["erc_errors"])

    assert presets["fault_dig_contention"]["erc_passed"] is False
    assert any(e["code"] == "DIG_MULTI_DRIVER" for e in presets["fault_dig_contention"]["erc_errors"])


# ---------------------------------------------------------------------------
# Phase 0.3 & 0.4: ngspice, Co-Sim/Fuzzer & Verilog RTL Tests
# ---------------------------------------------------------------------------

def test_ngspice_opamp_parasitics():
    res = sim_opamp_matrix_parasitics()
    by_rf = {c["rf_ohm"]: c for c in res["cases"]}
    assert by_rf[2000]["safe_for_matrix"] is True
    assert by_rf[10000]["safe_for_matrix"] is True
    # High feedback resistor on CH446Q summing node causes substantial peaking & overshoot
    assert by_rf[47000]["matrix"]["peaking_db"] > by_rf[2000]["matrix"]["peaking_db"] + 3.0
    assert by_rf[100000]["matrix"]["overshoot_pct"] > 30.0
    assert by_rf[100000]["safe_for_matrix"] is False


def test_ngspice_i2c_switch_comparison():
    res = sim_i2c_switch_comparison()
    for sc in res["scenarios"]:
        assert sc["CB3Q"]["v_ol_v"] < sc["CH446Q"]["v_ol_v"]
        assert sc["CB3Q"]["t_rise_10_90_ns"] < sc["CH446Q"]["t_rise_10_90_ns"]
        assert sc["CB3Q"]["passes_i2c_spec"] is True
    # 1MHz Fast-Mode Plus fails on CH446Q due to capacitance & V_OL
    fm_plus = next(s for s in res["scenarios"] if s["freq_hz"] >= 1e6)
    assert fm_plus["CH446Q"]["passes_i2c_spec"] is False


def test_ngspice_psrr_ripple_replay():
    res = sim_psrr_ripple_replay()
    assert res["stage1_ripple_vpp_mv"] > 20.0
    assert res["naive_dc_output_noise_mvpp"] < 0.01
    assert res["injected_raw_output_noise_mvpp"] > 1.0
    assert res["filtered_output_noise_mvpp"] < res["injected_raw_output_noise_mvpp"] * 0.2


def test_impedance_cosim_accuracy():
    res = characterize_and_cosim()
    assert res["naive_max_complex_error_pct"] > 15.0
    assert res["cosim_max_complex_error_pct"] < 1.0


def test_adaptive_fuzzer_convergence_and_soa():
    res = run_adaptive_fuzzer()
    assert res["soa_clamp_verified"] is True
    assert res["zoom_knee_concentration_pct"] >= 50.0
    assert res["adaptive_error_ma"] <= res["uniform_error_ma"] + 5.0
    assert abs(res["adaptive_icrit_a"] - res["true_icrit_a"]) < 0.05


def test_verilog_fpga_crossbar():
    rtl_top = ROOT / "rtl" / "fpga_crossbar.v"
    rtl_tb = ROOT / "rtl" / "tb_fpga_crossbar.v"
    with tempfile.TemporaryDirectory(prefix="vbench_rtl_") as tmpdir:
        vvp_path = os.path.join(tmpdir, "sim.vvp")
        subprocess.run(
            ["iverilog", "-g2012", "-o", vvp_path, str(rtl_top), str(rtl_tb)],
            check=True,
            capture_output=True,
            text=True,
        )
        run = subprocess.run(["vvp", vvp_path], check=True, capture_output=True, text=True)
        assert "ALL FPGA CROSSBAR TESTS PASSED" in run.stdout
