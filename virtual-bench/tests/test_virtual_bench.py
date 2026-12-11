"""Automated pytest suite verifying P0.1 spec/router, P0.2 ERC/VirtualBench, presets, ngspice, co-sim/fuzzer, and RTL."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from virtual_bench.bench_api import VirtualBench, run_agent_session_demo
from virtual_bench.erc import BoardState, run_erc
from virtual_bench.fuzzer import (
    _select_next_zoom_points,
    benchmark_adaptive_fuzzer,
    characterize_and_cosim,
    run_adaptive_fuzzer,
)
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
    REV1_ANALOG_BUS_COUNT,
    REV1_BRIDGE_LINE_COUNT,
    REV1_DIGITAL_BRIDGE_PINS_PER_BAY,
    REV1_OD_BUS_COUNT,
    SWITCH_MODELS,
    TILE_LIBRARY,
    TileDef,
    ZONE_ALLOWED_RAILS,
    ZONE_VOLTAGE_LIMITS,
    build_default_board_spec,
    export_tile_library_json,
    normalize_rail_name,
)
from virtual_bench.spice_backannotate import (
    export_route_subckt,
    export_routing_to_spice,
    sanitize_spice_identifier,
)
from virtual_bench.spice_sim import (
    _ensure_ngspice,
    _measure_step_overshoot,
    _run_ngspice_deck,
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
    assert TILE_LIBRARY["OPA172_OPAMP"].v_supply_max == 36.0
    assert ZONE_VOLTAGE_LIMITS["ANALOG"] == (-15.0, 15.0)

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

    # Empty bay rail checks: DIGITAL 3.6V ceiling, ANALOG ±15V pads, POWER ±40V, UNKNOWN_RAIL, INVALID_ZONE_RAIL, NONZERO_GND
    r_empty = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={},
            bay_rails={
                "D2": {"VDD_DIG": 5.0, "VNEG": -5.0, "MYSTERY": 1.0, "GND": 0.5},
                "A2": {"VPOS": 16.0, "VNEG": -16.0},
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
    }.issubset(codes)
    a2_errs = [e for e in r_empty.errors if e.bay_id == "A2"]
    assert len(a2_errs) == 2 and all(e.code == "ZONE_VOLTAGE_LIMIT" for e in a2_errs)

    # Rev-1.1: ±12 V..±15 V dual-supply Analog pads are legal on an empty bay
    r_ana_pads = run_erc(BoardState(spec=spec, seated_tiles={}, bay_rails={"A2": {"VPOS": 15.0, "VNEG": -15.0}}))
    assert r_ana_pads.passed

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
        # Forced onto the CH446Q matrix (explicit ANALOG_SIGNAL) with a +/-8 V swing > +/-6 V CH446Q limit
        LogicalNet("CH446Q_OVER_V", [("A0", 6), ("A1", 1)], net_class="ANALOG_SIGNAL", max_voltage_v=8.0, min_voltage_v=-8.0),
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
    assert ("CH446Q_OVER_V", "CROSSPOINT_VNEG_LIMIT") in sw_errors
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
        assert p["spice_backannotation"] is not None
        assert ".subckt tessera_preset_" in p["spice_backannotation"]["spice_text"]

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
    assert res["sourced_parasitics"]["sum_node_c_total_pf"] > 100.0
    assert res["sourced_parasitics"]["sum_node_c_bus_shunt_pf"] > 0.0
    by_rf = {c["rf_ohm"]: c for c in res["cases"]}

    # Rf=2 kOhm MUST fail safe_for_matrix due to CH446Q R_on DC gain error (> 0.5 dB)
    assert by_rf[2000]["dc_gain_error_db"] > 1.0
    assert by_rf[2000]["passes_dc_gain"] is False
    assert by_rf[2000]["safe_for_matrix"] is False

    # Rf=10 kOhm passes DC gain accuracy with dedicated bay GND pad, but ~114.5 pF summing cap adds peaking
    assert by_rf[10000]["passes_dc_gain"] is True
    assert by_rf[10000]["matrix"]["peaking_db"] > 2.0

    # High Rf causes severe peaking, high overshoot, and unsettled step response (20 ns delay subtracted)
    assert by_rf[47000]["matrix"]["peaking_db"] > by_rf[2000]["matrix"]["peaking_db"] + 8.0
    assert by_rf[47000]["matrix"]["settled"] is False
    assert by_rf[47000]["matrix"]["settle_ns"] <= 2480.5
    assert by_rf[100000]["matrix"]["overshoot_pct"] > 50.0
    assert by_rf[100000]["matrix"]["settled"] is False
    assert by_rf[100000]["safe_for_matrix"] is False


def test_ngspice_i2c_switch_comparison():
    res = sim_i2c_switch_comparison()
    assert "30%-70%" in res["rise_time_thresholds"]
    assert res["sourced_parasitics"]["CB3Q_resource"] == "OD_BUS0"
    assert res["sourced_parasitics"]["CH446Q_resource"] == "ABUS0"

    for sc in res["scenarios"]:
        assert sc["CB3Q"]["v_ol_mcu_v"] < sc["CH446Q"]["v_ol_mcu_v"]
        assert sc["CB3Q"]["v_ol_sensor_ack_v"] < sc["CH446Q"]["v_ol_sensor_ack_v"]
        assert sc["CB3Q"]["v_ol_sensor_ack_v"] > sc["CB3Q"]["v_ol_mcu_v"]
        assert sc["CB3Q"]["t_rise_30_70_ns"] < sc["CH446Q"]["t_rise_30_70_ns"]
        assert sc["CB3Q"]["passes_i2c_spec"] is True

    # 1MHz Fast-Mode Plus fails on CH446Q under sensor ACK V_OL (> 0.4 V)
    fm_plus = next(s for s in res["scenarios"] if s["freq_hz"] >= 1e6)
    assert fm_plus["CH446Q"]["v_ol_sensor_ack_v"] > 0.4
    assert fm_plus["CH446Q"]["passes_i2c_spec"] is False


def test_ngspice_psrr_ripple_replay():
    res = sim_psrr_ripple_replay()
    # Stage-1 buck settled past 23 kHz LC startup transient (>= 300 us, drift < 5 mV)
    assert res["stage1_settle_us"] >= 300.0
    assert res["stage1_startup_drift_mv"] < 5.0
    # High-resolution PWL preserves 5 ns switching edges (<= 4 ns spacing)
    assert res["pwl_num_points"] >= 1500
    assert res["pwl_dt_ns"] <= 4.0
    assert res["stage1_ripple_vpp_mv"] > 20.0
    # Realistic 10 mA Stage-2 supply current creates ~100 mV IR drop across 10 Ohm RC filter
    assert 80.0 <= res["rc_filter_dc_drop_mv"] <= 120.0
    # 50 Ohm AWG + Bias-T into 100 nF decoupling exhibits >10 dB attenuation (buffer required)
    assert res["awg_biast_attenuation_db"] > 10.0
    assert res["awg_buffer_required"] is True
    # Buffered raw replay vs naive DC vs RC-filtered PSRR attenuation
    assert res["naive_dc_output_noise_mvpp"] < 0.01
    assert res["injected_raw_output_noise_mvpp"] > 1.0
    assert res["filtered_output_noise_mvpp"] < res["injected_raw_output_noise_mvpp"] * 0.1
    assert res["attenuation_db"] > 25.0


def test_impedance_cosim_accuracy():
    res = characterize_and_cosim()
    assert res["naive_max_complex_error_pct"] > 15.0
    assert res["cosim_max_complex_error_pct"] < 1.0


def test_adaptive_fuzzer_convergence_and_soa():
    # Production run_adaptive_fuzzer executes ONLY coarse + zoom budget (no 60-pt oracle)
    prod = run_adaptive_fuzzer()
    assert prod["eval_count"] == prod["budget"] == 24
    assert "dense_reference" not in prod and "uniform_samples" not in prod
    assert prod["soa_clamp_verified"] is True
    ovd = prod["opamp_phase_reversal_corner"]
    assert ovd["sweep_mode"] == "dc"
    assert len(ovd["points"]) >= 40
    assert abs(ovd["detected_threshold_v"] - 2.85) <= 0.1

    # Decoupled benchmark harness verifies adaptive strictly beats uniform with zero target leakage
    res = benchmark_adaptive_fuzzer()
    assert res["soa_clamp_verified"] is True
    assert res["zoom_knee_concentration_pct"] >= 50.0
    assert res["adaptive_error_ma"] < res["uniform_error_ma"]
    assert res["adaptive_error_ma"] < 10.0
    assert abs(res["adaptive_icrit_a"] - res["true_icrit_a"]) < 0.015


def test_p03_fuzzer_anti_leakage_midpoint_and_runner_hardening(monkeypatch):
    # 1. Shifted-knee invariance proves ZERO 4.75V / [1.15, 1.60] target leakage!
    shifted = benchmark_adaptive_fuzzer(knee_current_a=0.85)
    assert shifted["knee_band_a"][0] < 0.85 < shifted["knee_band_a"][1]
    assert shifted["zoom_knee_concentration_pct"] >= 45.0
    assert shifted["adaptive_error_ma"] < shifted["uniform_error_ma"]
    assert shifted["adaptive_error_ma"] < 15.0

    # 2. _select_next_zoom_points never stalls on a fixed midpoint when all intervals < 0.004 A
    tight_samples = [
        {"i_load_a": 1.000 + k * 0.00005, "v_real_v": 4.9 - k * 0.01, "divergence_score": 10.0 + k * 5.0}
        for k in range(5)
    ]
    tight_samples.append({"i_load_a": 1.0004, "v_real_v": 4.8, "divergence_score": 40.0})
    picks = _select_next_zoom_points(tight_samples, count=2, min_spacing_a=0.004)
    assert len(picks) == 2
    assert picks[0] != pytest.approx(0.5 * (1.0 + 1.0004))

    # 3. _measure_step_overshoot subtracts 20 ns delay and flags unsettled ringing traces
    import numpy as np

    t = np.linspace(0.0, 100e-9, 501)
    v_ring = np.where(t < 20e-9, 0.0, 1.0 + 0.15 * np.sin(2.0 * np.pi * 50e6 * (t - 20e-9)))
    ov_r, set_r, settled_r = _measure_step_overshoot(t, v_ring, 1.0, t_delay_s=20e-9)
    assert settled_r is False
    assert set_r == pytest.approx(80.0, abs=0.5)
    assert ov_r >= 14.0

    # 4. NGSPICE_BIN invalid override raises explicit RuntimeError (not AssertionError)
    monkeypatch.setenv("NGSPICE_BIN", "definitely_nonexistent_ngspice_binary_xyz")
    with pytest.raises(RuntimeError, match="NGSPICE_BIN"):
        _ensure_ngspice()


def test_verilog_fpga_crossbar():
    rtl_top = ROOT / "rtl" / "fpga_crossbar.v"
    rtl_tb = ROOT / "rtl" / "tb_fpga_crossbar.v"
    with tempfile.TemporaryDirectory(prefix="vbench_rtl_") as tmpdir:
        vvp_path = os.path.join(tmpdir, "sim.vvp")
        comp = subprocess.run(
            ["iverilog", "-g2012", "-Wall", "-o", vvp_path, str(rtl_top), str(rtl_tb)],
            check=True,
            capture_output=True,
            text=True,
        )
        assert comp.stderr.strip() == "", f"Unexpected iverilog warnings:\n{comp.stderr}"
        run = subprocess.run(["vvp", vvp_path], check=True, capture_output=True, text=True)
        for test_num in range(1, 9):
            assert f"PASS Test {test_num}:" in run.stdout, f"Missing PASS Test {test_num} in:\n{run.stdout}"
        assert "ALL FPGA CROSSBAR TESTS PASSED" in run.stdout


def test_p04_yosys_ice40_synthesis():
    """Synthesize rtl/fpga_crossbar.v for Lattice iCE40HX and verify BRAM, SB_IO, IO count & LUT budget."""
    yosys_bin = shutil.which("yosys") or shutil.which("yowasp-yosys")
    assert yosys_bin is not None, "Neither yosys nor yowasp-yosys found on PATH."
    with tempfile.TemporaryDirectory(prefix="vbench_yosys_") as tmpdir:
        stat_path = os.path.join(tmpdir, "synth_stat.json").replace("\\", "/")
        cmd = (
            "read_verilog -lib +/ice40/cells_sim.v; "
            "read_verilog rtl/fpga_crossbar.v; "
            "hierarchy -check -top fpga_crossbar; "
            "proc; opt; scc -expect 0; "
            "synth_ice40 -top fpga_crossbar -device hx -noabc9; "
            "scc -expect 0; "
            f"tee -q -o {stat_path} stat -json"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.run(
            [yosys_bin, "-q", "-p", cmd],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            creationflags=creationflags,
        )
        assert proc.returncode == 0, f"Yosys synthesis failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        with open(stat_path, "r", encoding="utf-8") as f:
            stats = json.load(f)

    top_mod = stats["modules"]["\\fpga_crossbar"]
    cells = top_mod["num_cells_by_type"]

    # Exact 56 user IOs (2 clk/rst + 24 bay_drive + 24 tile_sense + 6 SPI/safety) -> locks >=64-IO package
    assert top_mod["num_port_bits"] == 56
    # Explicit 24x SB_IO tristate primitives (no behavioral bufif1)
    assert cells.get("SB_IO", 0) == 24
    # Real 1024x24 BRAM inference: 6x SB_RAM40_4K (1024x4 each) with zero unmapped memories
    assert cells.get("SB_RAM40_4K", 0) == 6
    assert top_mod["num_memories"] == 0
    # Zero inferred latches
    assert not any("LATCH" in k.upper() for k in cells)
    # Fits comfortably inside Lattice iCE40HX4K-TQ144 (3,520 LUTs, 20 BRAMs, 96 IOs)
    assert 0 < cells.get("SB_LUT4", 0) <= 3520


def _load_pnr_gate():
    spec_obj = importlib.util.spec_from_file_location("pnr_timing_check", ROOT / "rtl" / "pnr_timing_check.py")
    assert spec_obj is not None and spec_obj.loader is not None
    mod = importlib.util.module_from_spec(spec_obj)
    spec_obj.loader.exec_module(mod)
    return mod


def test_p07_nextpnr_ice40_pnr_timing_gate():
    """iCE40HX4K-TQ144 place-and-route + icetime STA with the 56-IO .pcf (Phase 0.7, #29).

    CI runs ``rtl/pnr_timing_check.py --json-out`` first and exports TESSERA_PNR_METRICS so this
    test re-checks the same routed result instead of running nextpnr twice.
    """
    gate = _load_pnr_gate()

    # .pcf covers exactly the 56 top-level IOs, each on a unique package pin
    pcf_lines = [ln.split() for ln in (ROOT / "rtl" / "fpga_crossbar_tq144.pcf").read_text().splitlines() if ln.startswith("set_io ")]
    names = [ln[1] for ln in pcf_lines]
    pins = [ln[2] for ln in pcf_lines]
    assert len(names) == 56 and len(set(names)) == 56 and len(set(pins)) == 56
    assert sum(1 for n in names if n.startswith("bay_drive[")) == 24
    assert sum(1 for n in names if n.startswith("tile_sense[")) == 24
    assert {"clk", "rst_n", "spi_sclk", "spi_mosi", "spi_miso", "spi_cs_n", "safe_tristate_n", "fault_irq"} <= set(names)

    metrics_path = os.environ.get("TESSERA_PNR_METRICS")
    if metrics_path and Path(metrics_path).is_file():
        metrics = json.loads(Path(metrics_path).read_text())
    else:
        try:
            metrics = gate.run_flow()
        except RuntimeError as exc:
            if "Missing FPGA toolchain" in str(exc) and not os.environ.get("CI"):
                pytest.skip(str(exc))
            raise

    assert gate.check_metrics(metrics) == [], metrics
    assert metrics["device"] == "iCE40HX4K-TQ144"
    assert metrics["target_mhz"] >= gate.DEFAULT_TARGET_MHZ
    assert metrics["nextpnr"]["unrouted_nets"] == 0
    assert metrics["slack_ns"] > 0.0
    assert metrics["nextpnr"]["utilisation"]["SB_IO"]["used"] == 56
    assert metrics["nextpnr"]["utilisation"]["ICESTORM_RAM"]["used"] == 6


# ---------------------------------------------------------------------------
# Phase 0.5 (#9): Rev-1 Spec Freeze & Route-to-SPICE Parasitic Back-Annotation
# ---------------------------------------------------------------------------

def test_p05_rev1_spec_freeze_and_boardspec_consistency():
    spec_direct = BoardSpec()
    spec_factory = build_default_board_spec()

    assert spec_direct.num_analog_buses == REV1_ANALOG_BUS_COUNT == 12
    assert spec_direct.num_od_buses == REV1_OD_BUS_COUNT == 2
    assert spec_direct.num_bridge_lines == REV1_BRIDGE_LINE_COUNT == 4
    assert spec_direct.bridge_pins_per_digital_bay == REV1_DIGITAL_BRIDGE_PINS_PER_BAY == 3
    assert spec_direct.total_crosspoint_switches() == spec_factory.total_crosspoint_switches() == 596
    assert spec_direct.ch446q_ic_count() == spec_factory.ch446q_ic_count() == 6

    for bid in ("D0", "D1", "D2"):
        assert spec_direct.bays[bid].bridge_pins == [6, 7, 8]
        assert spec_factory.bays[bid].bridge_pins == [6, 7, 8]

    # Direct BoardSpec(bridge_pins_per_digital_bay=...) must build matching bays & clamp bounds
    spec_2 = BoardSpec(bridge_pins_per_digital_bay=2)
    assert spec_2.bridge_pins_per_digital_bay == 2
    assert spec_2.bays["D0"].bridge_pins == [7, 8]

    spec_hi = BoardSpec(bridge_pins_per_digital_bay=99)
    assert spec_hi.bridge_pins_per_digital_bay == 4
    assert spec_hi.bays["D0"].bridge_pins == [5, 6, 7, 8]

    spec_lo = BoardSpec(bridge_pins_per_digital_bay=-2)
    assert spec_lo.bridge_pins_per_digital_bay == 0
    assert spec_lo.bays["D0"].bridge_pins == []

    # Deterministic 6-chip CH446Q bank partitioning & bus shunt / off-fabric C_oss math
    assert len(spec_direct.ch446q_bus_banks("ABUS0")) == 5
    assert len(spec_direct.ch446q_bus_banks("BRIDGE0")) == 6
    assert spec_direct.ch446q_port_bank_id("A0.P2") != spec_direct.ch446q_port_bank_id("A1.P2")
    assert spec_direct.ch446q_port_bank_id("A1.P2") == spec_direct.ch446q_port_bank_id("A1.P3")
    assert spec_direct.ch446q_port_bank_id("D0.P8") == "U_CH446Q_BR_0"

    # ABUS0 with A0.P2, A1.P2, A1.P3 activates 2 chips -> 3 inactive * 12 pF + 8 pF trace = 44.0 pF
    assert spec_direct.bus_shunt_capacitance_pf("ABUS0", ["A0.P2", "A1.P2", "A1.P3"]) == pytest.approx(44.0)
    # BRIDGE0 with D0.P8, A0.P3 activates 2 chips -> 4 inactive * 12 pF + 10 pF trace = 58.0 pF
    assert spec_direct.bus_shunt_capacitance_pf("BRIDGE0", ["D0.P8", "A0.P3"]) == pytest.approx(58.0)
    # OD_BUS0 with 2 active ports out of 6 -> 4 inactive * 3.5 pF + 5 pF trace = 19.0 pF
    assert spec_direct.bus_shunt_capacitance_pf("OD_BUS0", ["D0.P1", "D1.P1"], total_bus_ports=6) == pytest.approx(19.0)

    # Pin off-state parallel switch fabric C_oss
    assert spec_direct.pin_off_fabric_capacitance_pf("D0", 1, ["POGO_CONTACT", "CB3Q_FET_BUS"]) == pytest.approx(6.0)
    assert spec_direct.pin_off_fabric_capacitance_pf("D0", 1, ["POGO_CONTACT", "FPGA_IO_BUFFER"]) == pytest.approx(3.5)
    assert spec_direct.pin_off_fabric_capacitance_pf("D0", 8, ["POGO_CONTACT", "CH446Q_PASS"]) == pytest.approx(6.0)
    assert spec_direct.pin_off_fabric_capacitance_pf("D0", 8, ["POGO_CONTACT", "FPGA_IO_BUFFER"]) == pytest.approx(12.0)
    assert spec_direct.pin_off_fabric_capacitance_pf("A0", 2, ["POGO_CONTACT", "CH446Q_PASS"]) == pytest.approx(0.0)


def test_p05_route_to_spice_subckt_topologies():
    assert sanitize_spice_identifier("A0.P2") == "A0_P2"
    assert sanitize_spice_identifier("1_bad-net/name") == "N_1_bad_net_name"

    bench = VirtualBench()
    bench.place_tile("D0", "RP2040_XIAO")
    bench.place_tile("D1", "BME280_I2C")
    bench.place_tile("A0", "OPA172_OPAMP")
    bench.place_tile("A1", "PASSIVE_RC_PAIR")
    bench.place_tile("P0", "TPS5430_BUCK")
    bench.place_tile("P1", "SHUNT_100MOHM")

    bench.connect_net(LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], max_voltage_v=3.3))
    bench.connect_net(LogicalNet("SPI_SCK", [("D0", 3), ("D1", 2), ("LOGIC_ANALYZER", "CH0")], max_voltage_v=3.3))
    bench.connect_net(LogicalNet("DAC_BRIDGE", [("D0", 8), ("A0", 3)], max_voltage_v=3.3))
    bench.connect_net(LogicalNet("AMP_SUM", [("A0", 2), ("A1", 2), ("A1", 3)], max_voltage_v=5.0, min_voltage_v=-5.0))
    bench.connect_net(LogicalNet("AMP_OUT", [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], max_voltage_v=10.0, min_voltage_v=-10.0))
    bench.connect_net(LogicalNet("AMP_RG_GND", [("A1", 4), ("GND", "RAIL")], net_class="RAIL", max_voltage_v=0.0))
    bench.connect_net(LogicalNet("VIN_FEED", [("P0", 1), ("VIN_PWR", "RAIL")], est_current_ma=2500.0, max_voltage_v=12.0))

    routing = bench.route_all()
    assert routing.success, f"Expected clean routing: {routing.failed_nets}"
    by_name = {a.net_name: a for a in routing.allocations}

    # 1. Passive ABUS summing node: total C matches router exactly (70.5 pF branches + 44.0 pF bus shunt = 114.5 pF)
    exp_sum = export_route_subckt(by_name["AMP_SUM"], bench.spec, seated_tiles=bench.seated_tiles)
    assert exp_sum.total_c_pf == pytest.approx(114.5, abs=0.05)
    assert exp_sum.total_c_pf == pytest.approx(by_name["AMP_SUM"].c_total_pf, abs=0.05)
    assert exp_sum.c_bus_shunt_pf == pytest.approx(44.0)
    assert exp_sum.ports == ["A0_P2", "A1_P2", "A1_P3", "gnd_ref"]
    assert "L_br_1 " in exp_sum.spice_text and "C_hub n_hub gnd_ref" in exp_sum.spice_text

    # RC-only mode strips inductors while preserving exact capacitance
    exp_sum_rc = export_route_subckt(by_name["AMP_SUM"], bench.spec, include_inductance=False)
    assert "L_br_" not in exp_sum_rc.spice_text
    assert exp_sum_rc.max_pair_l_nh == 0.0
    assert exp_sum_rc.total_c_pf == pytest.approx(exp_sum.total_c_pf)

    # 2. Instrument load toggle removes exact 15 pF SCOPE_CH1 load capacitance
    exp_out_with = export_route_subckt(by_name["AMP_OUT"], bench.spec, include_instrument_loads=True)
    exp_out_without = export_route_subckt(by_name["AMP_OUT"], bench.spec, include_instrument_loads=False)
    assert exp_out_with.total_c_pf - exp_out_without.total_c_pf == pytest.approx(15.0, abs=0.05)

    # 3. Routed GND rail tap does not collide case-insensitively with substrate reference gnd_ref
    exp_gnd = export_route_subckt(by_name["AMP_RG_GND"], bench.spec)
    assert "GND" in exp_gnd.ports and "gnd_ref" in exp_gnd.ports
    assert len({p.lower() for p in exp_gnd.ports}) == len(exp_gnd.ports)

    # 4. Mixed-zone bridge includes D0.P8 FPGA off-state cap (6 pF) + 58 pF bridge bus shunt
    exp_br = export_route_subckt(by_name["DAC_BRIDGE"], bench.spec)
    assert exp_br.c_bus_shunt_pf == pytest.approx(58.0)
    assert exp_br.total_c_pf == pytest.approx(by_name["DAC_BRIDGE"].c_total_pf, abs=0.05)

    # 5. Open-drain I2C uses CB3Q symmetric branches + 19 pF OD bus shunt + 6 pF FPGA C_oss per pin
    exp_i2c = export_route_subckt(by_name["I2C_SDA"], bench.spec)
    assert exp_i2c.c_bus_shunt_pf == pytest.approx(19.0)
    assert exp_i2c.total_c_pf == pytest.approx(46.0, abs=0.05)

    # 6. FPGA_CROSSBAR uses active 5 ns transmission-line buffer, identifies D0.P3 DIG_OUT driver, and zero-load LA tap
    exp_spi = export_route_subckt(by_name["SPI_SCK"], bench.spec, seated_tiles=bench.seated_tiles)
    assert exp_spi.driver_endpoint == "D0.P3"
    assert exp_spi.c_bus_shunt_pf == 0.0
    assert "T_xbar_pd" in exp_spi.spice_text and "TD=5n" in exp_spi.spice_text
    assert "E_la_" in exp_spi.spice_text and "E_iob_" in exp_spi.spice_text

    # Lumped delay (Sub-CCT decks, issue #66): an RC with tau = t_pd in place of the T line
    exp_rc = export_route_subckt(by_name["SPI_SCK"], bench.spec, seated_tiles=bench.seated_tiles, delay_model="lumped")
    assert "T_xbar_pd" not in exp_rc.spice_text
    assert "R_xbar_pd n_xbar_src n_xbar_core 1k" in exp_rc.spice_text and "C_xbar_pd n_xbar_core gnd_ref 5p" in exp_rc.spice_text
    with pytest.raises(ValueError):
        export_route_subckt(by_name["SPI_SCK"], bench.spec, delay_model="pade")

    # Explicit tuple driver_endpoint override works cleanly
    exp_spi_override = export_route_subckt(by_name["SPI_SCK"], bench.spec, driver_endpoint=("D1", 2))
    assert exp_spi_override.driver_endpoint == "D1.P2"

    # Custom rail-clamp BoardSpec exposes target rail as a port on RAIL_<target> allocations
    custom_spec = build_default_board_spec()
    custom_spec.bays["A0"].rail_clamp_pins = [1]
    clamp_routing = AutoRouter(custom_spec).route(
        [LogicalNet("CLAMP_VPOS", [("A0", 1), ("VPOS", "RAIL")], net_class="RAIL")],
        {"A0": TILE_LIBRARY["OPA172_OPAMP"]},
    )
    assert clamp_routing.success
    exp_clamp = export_route_subckt(clamp_routing.allocations[0], custom_spec)
    assert exp_clamp.ports == ["A0_P1", "VPOS", "gnd_ref"]
    assert "L_br_1 n_mid_1 VPOS " in exp_clamp.spice_text

    # 7. Power rail DIRECT_TIE emits micro-ohm non-singular tie
    exp_vin = export_route_subckt(by_name["VIN_FEED"], bench.spec)
    assert "1e-06" in exp_vin.spice_text

    # 8. Full-board export via VirtualBench
    board_exp = bench.export_spice_netlist()
    assert board_exp.top_subckt_name == "tessera_board_interconnect"
    assert len(board_exp.net_exports) == 7
    assert ".subckt tessera_board_interconnect " in board_exp.spice_text
    assert "X_AMP_SUM " in board_exp.spice_text and "X_SPI_SCK " in board_exp.spice_text
    assert json.dumps(board_exp.to_dict())

    # 9. Partial/failed routing raises ValueError unless allow_partial=True
    failed_routing = bench.router.route(
        [LogicalNet("BAD_NET", [("A0", 2), ("A0", 2)])],
        bench.seated_tiles,
    )
    assert not failed_routing.success
    with pytest.raises(ValueError):
        export_routing_to_spice(failed_routing, bench.spec)


def test_p05_ngspice_backannotated_subckt_execution():
    """Execute exported passive CH446Q, active FPGA_CROSSBAR, and full-board .subckt netlists in ngspice."""
    spec = build_default_board_spec()
    router = AutoRouter(spec)
    tiles = {
        "D0": TILE_LIBRARY["RP2040_XIAO"],
        "D1": TILE_LIBRARY["BME280_I2C"],
        "D2": TILE_LIBRARY["SHT40_I2C"],
        "A0": TILE_LIBRARY["OPA172_OPAMP"],
        "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"],
    }
    nets = [
        LogicalNet("ANA_LINK", [("A0", 2), ("A1", 2)], max_voltage_v=5.0),
        LogicalNet("AMP_RG_GND", [("A1", 4), ("GND", "RAIL")], net_class="RAIL", max_voltage_v=0.0),
        LogicalNet(
            "FPGA_FANOUT",
            [("D0", 3), ("D1", 3), ("D2", 2), ("LOGIC_ANALYZER", "CH0")],
            max_voltage_v=3.3,
        ),
    ]
    routing = router.route(nets, tiles)
    assert routing.success, f"Routing failed: {routing.failed_nets}"
    by_name = {a.net_name: a for a in routing.allocations}

    # A. Verify CH446Q passive pi-network DC drop and AC -3 dB roll-off in ngspice
    ana_exp = export_route_subckt(by_name["ANA_LINK"], spec, seated_tiles=tiles)
    deck_ana = f"""* P0.5 Back-Annotated Passive CH446Q Verification
{ana_exp.spice_text}
V_src src 0 DC 1.0 AC 1.0
X_ana src load 0 {ana_exp.subckt_name}
R_load load 0 1k

.control
set wr_singlescale
set wr_vecnames
ac dec 40 1k 100Meg
let vmag = vm(load)
wrdata ana_ac.dat vmag
.endc
.end
"""
    ana_out = _run_ngspice_deck(deck_ana, ["ana_ac.dat"])
    _, ac_arr = ana_out["ana_ac.dat"]
    freq_hz = ac_arr[:, 0]
    vmag = ac_arr[:, 1]

    # Exact DC voltage divider: 1000 / (1000 + 2 * 65.03) = 0.88491 V
    expected_dc = 1000.0 / (1000.0 + by_name["ANA_LINK"].r_series_ohm)
    assert abs(float(vmag[0]) - expected_dc) < 1e-3

    # Verify -3 dB bandwidth drops into MHz range consistent with ~100 pF bus + switch capacitance
    below_3db = freq_hz[vmag <= float(vmag[0]) / (2.0 ** 0.5)]
    assert len(below_3db) > 0
    f_3db_mhz = float(below_3db[0]) / 1e6
    assert 10.0 < f_3db_mhz < 60.0

    # B. Verify FPGA_CROSSBAR active 1:2 fanout isolation, 5 ns propagation delay, and LA tap in ngspice
    fpga_exp = export_route_subckt(by_name["FPGA_FANOUT"], spec, seated_tiles=tiles)
    assert fpga_exp.driver_endpoint == "D0.P3"
    port_args = " ".join(fpga_exp.port_map[ep] for ep in fpga_exp.port_map) + " 0"
    # Map D0.P3=drv, D1.P3=rx_ok, D2.P2=rx_shorted, LOGIC_ANALYZER=la_tap
    node_alias = {
        "D0.P3": "drv_in",
        "D1.P3": "rx_ok",
        "D2.P2": "rx_short",
        "LOGIC_ANALYZER": "la_tap",
    }
    inst_nodes = " ".join(node_alias[ep] for ep in fpga_exp.port_map) + " 0"
    deck_fpga = f"""* P0.5 Back-Annotated Active FPGA_CROSSBAR Verification ({port_args})
{fpga_exp.spice_text}
V_drv drv_in 0 PULSE(0 3.3 10n 0.5n 0.5n 30n 60n)
X_fpga {inst_nodes} {fpga_exp.subckt_name}
R_ok rx_ok 0 10Meg
R_short rx_short 0 10
R_la la_tap 0 10Meg

.control
set wr_singlescale
set wr_vecnames
tran 0.1n 40n
wrdata fpga_tran.dat v(drv_in) v(rx_ok) v(rx_short) v(la_tap)
.endc
.end
"""
    fpga_out = _run_ngspice_deck(deck_fpga, ["fpga_tran.dat"])
    _, tr = fpga_out["fpga_tran.dat"]
    t_ns = tr[:, 0] * 1e9
    v_drv = tr[:, 1]
    v_ok = tr[:, 2]
    v_short = tr[:, 3]
    v_la = tr[:, 4]

    # Active IOB isolation: heavy 10 Ohm short on rx_short pulls rx_short low (< 0.4 V)
    # without affecting rx_ok or la_tap (> 3.25 V)!
    assert float(v_short[-1]) < 0.4
    assert float(v_ok[-1]) > 3.25
    assert float(v_la[-1]) > 3.25

    # Propagation delay from drv_in 50% crossing to la_tap & rx_ok 50% crossing (~5.0 ns + IOB RC)
    t_drv_50 = float(t_ns[v_drv >= 1.65][0])
    t_la_50 = float(t_ns[v_la >= 1.65][0])
    t_ok_50 = float(t_ns[v_ok >= 1.65][0])
    assert 4.5 <= (t_la_50 - t_drv_50) <= 6.5
    assert 4.5 <= (t_ok_50 - t_drv_50) <= 8.5

    # C. Full board wrapper .subckt executes cleanly in ngspice (including routed GND vs gnd_ref)
    board_exp = export_routing_to_spice(routing, spec, seated_tiles=tiles)
    board_inst_nodes = []
    for ep in board_exp.port_map:
        board_inst_nodes.append("0" if ep == "GND" else f"n_{board_exp.port_map[ep]}")
    board_inst_nodes.append("0")
    deck_board = f"""* P0.5 Full-Board Interconnect Wrapper Verification
{board_exp.spice_text}
X_board {' '.join(board_inst_nodes)} {board_exp.top_subckt_name}
V_a0 n_A0_P2 0 DC 2.0
R_a1 n_A1_P2 0 1k
R_a1_rg n_A1_P4 0 1k
V_d0 n_D0_P3 0 DC 3.3
R_d1 n_D1_P3 0 100k
R_d2 n_D2_P2 0 100k
R_la n_LOGIC_ANALYZER 0 100k

.control
set wr_singlescale
set wr_vecnames
dc V_a0 2.0 2.0 1.0
wrdata board_dc.dat v(n_A1_P2) v(n_D1_P3)
.endc
.end
"""
    board_out = _run_ngspice_deck(deck_board, ["board_dc.dat"])
    _, b_arr = board_out["board_dc.dat"]
    assert abs(float(b_arr[0, 1]) - 2.0 * expected_dc) < 2e-3
    assert abs(float(b_arr[0, 2]) - 3.3) < 5e-2


# ---------------------------------------------------------------------------
# Phase 0.6 (#10): VirtualBench Lifecycle, OCP Limits & Canonical State Snapshot
# ---------------------------------------------------------------------------

def test_p06_virtual_bench_lifecycle_and_ocp():
    bench = VirtualBench()
    bench.place_tile("D0", "RP2040_XIAO")
    bench.place_tile("D1", "BME280_I2C")

    # OCP validation: negative or > zone max rejected
    with pytest.raises(ValueError):
        bench.set_rail("D0", "VDD_DIG", 3.3, current_limit_a=0.0)
    with pytest.raises(ValueError):
        bench.set_rail("D0", "VDD_DIG", 3.3, current_limit_a=5.0)

    # OCP too low for RP2040 (est_supply_ma = 45 mA > 20 mA) blocks energize
    r_ocp = bench.set_rail("D0", "VDD_DIG", 3.3, current_limit_a=0.02)
    assert r_ocp["current_limit_a"] == 0.02
    bench.set_rail("D0", "GND", 0.0)
    bench.set_rail("D1", "VDD_DIG", 3.3, current_limit_a=0.1)
    bench.set_rail("D1", "GND", 0.0)
    bench.connect_net(LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], est_current_ma=3.0, max_voltage_v=3.3))

    en_fail = bench.energize()
    assert en_fail["energized"] is False
    assert any(e["code"] == "OCP_LIMIT_EXCEEDED" for e in en_fail["erc_errors"])

    # Raise OCP to 0.2A -> energizes cleanly with simulated telemetry
    bench.set_rail("D0", "VDD_DIG", 3.3, current_limit_a=0.2)
    en_ok = bench.energize()
    assert en_ok["energized"] is True

    snap = bench.get_state()
    assert snap["power_enabled"] is True
    assert snap["telemetry"]["D0"]["rails"]["VDD_DIG"]["current_ma"] == 45.0
    assert snap["telemetry"]["D0"]["rails"]["VDD_DIG"]["ocp_limit_a"] == 0.2
    assert json.dumps(snap)

    # Hot-switch interlock blocks new removal/clear methods while energized
    with pytest.raises(RuntimeError):
        bench.remove_tile("D1")
    with pytest.raises(RuntimeError):
        bench.clear_rail("D1", "VDD_DIG")
    with pytest.raises(RuntimeError):
        bench.disconnect_net("I2C_SDA")
    with pytest.raises(RuntimeError):
        bench.clear_board()

    bench.de_energize()
    assert bench.disconnect_net("I2C_SDA")["removed"] is True
    assert bench.disconnect_net("I2C_SDA")["removed"] is False
    assert bench.clear_rail("D1", "VDD_DIG")["cleared_rails"] == ["VDD_DIG"]
    assert bench.remove_tile("D1")["removed"] is True
    assert "D1" not in bench.seated_tiles
    assert "D1" not in bench.bay_rails
    assert bench.clear_board()["cleared"] is True
    assert not bench.seated_tiles and not bench.nets and not bench.bay_rails


# ---------------------------------------------------------------------------
# Phase 0.7 (#29): Hybrid ±6 V CH446Q + ±15 V ADG1414 HV_ABUS analog fabric
# ---------------------------------------------------------------------------

def test_p07_ch446q_limit_and_adg1414_hv_abus_spec():
    ch = SWITCH_MODELS["CH446Q_PASS"]
    assert (ch.v_min, ch.v_max) == (-6.0, 6.0)
    assert ch.v_max - ch.v_min <= 13.2  # CH446Q recommended VDD-VEE span

    hv = SWITCH_MODELS["ADG1414_HV"]
    assert (hv.v_min, hv.v_max) == (-15.0, 15.0)
    assert hv.r_on == pytest.approx(9.5)
    assert hv.c_oss == pytest.approx(8e-12)
    assert hv.c_gnd == pytest.approx(32e-12)

    spec = build_default_board_spec()
    assert spec.hv_abus_lanes == ["HV_ABUS0", "HV_ABUS1"]
    taps = spec.hv_abus_taps()
    assert len(taps) == 16
    assert {"RC0.T1", "RC0.T2", "RC1.T1", "RC1.T2", "SCOPE_CH1", "SCOPE_CH2", "AWG1"} <= set(taps)
    assert {"A0.P6", "A1.P1", "A2.P7"} <= set(taps)
    assert not any(t.startswith("D") or t.startswith("P") for t in taps)
    assert spec.adg1414_switch_count() == 32
    assert spec.adg1414_ic_count() == 4
    # CH446Q fabric itself is unchanged by the HV lanes
    assert spec.total_crosspoint_switches() == 596 and spec.ch446q_ic_count() == 6

    # HV lane shunt: 6 pF trace + 13 open ADG1414 taps * 8 pF
    assert spec.bus_shunt_capacitance_pf("HV_ABUS0", ["A0.P6", "A1.P1", "SCOPE_CH1"]) == pytest.approx(110.0)
    # HV-tapped bay pin carries 2 open ADG1414 sources (16 pF) unless routed over a lane
    assert spec.pin_off_fabric_capacitance_pf("A0", 6, ["POGO_CONTACT", "CH446Q_PASS"]) == pytest.approx(16.0)
    assert spec.pin_off_fabric_capacitance_pf("A0", 6, ["POGO_CONTACT", "ADG1414_HV"]) == pytest.approx(20.0)
    assert spec.pin_off_fabric_capacitance_pf("A0", 2, ["POGO_CONTACT", "CH446Q_PASS"]) == pytest.approx(0.0)

    no_hv = build_default_board_spec(num_hv_abus=0)
    assert no_hv.hv_abus_taps() == [] and no_hv.adg1414_ic_count() == 0


def test_p07_router_promotes_high_swing_nets_to_hv_abus_and_erc_gates():
    spec = build_default_board_spec()
    router = AutoRouter(spec)
    tiles = {"A0": TILE_LIBRARY["OPA172_OPAMP"], "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"]}
    rails = {"A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0}}
    nets = [
        LogicalNet("AMP_IN", [("AWG1", "OUT"), ("A0", 3)], max_voltage_v=3.3),
        LogicalNet("AMP_OUT", [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], max_voltage_v=10.0, min_voltage_v=-10.0),
        LogicalNet("AMP_SUM", [("A0", 2), ("A1", 2), ("A1", 3)], max_voltage_v=5.0, min_voltage_v=-5.0),
    ]
    res = router.route(nets, tiles, bay_rails=rails)
    assert res.success, res.failed_nets
    by_name = {a.net_name: a for a in res.allocations}
    assert by_name["AMP_OUT"].resolved_class == "HV_ANALOG"
    assert by_name["AMP_OUT"].resource == "HV_ABUS0"
    assert "ADG1414_HV" in by_name["AMP_OUT"].switches_used
    assert "CH446Q_PASS" not in by_name["AMP_OUT"].switches_used
    assert by_name["AMP_OUT"].c_bus_shunt_pf == pytest.approx(110.0)
    # ≤ ±6 V nets stay on the CH446Q matrix
    assert by_name["AMP_SUM"].resource.startswith("ABUS")
    assert by_name["AMP_IN"].resource.startswith("ABUS")

    report = run_erc(BoardState(spec=spec, seated_tiles=tiles, bay_rails=rails, nets=nets, routes=res.allocations))
    assert report.passed, report.summary()

    # Rail-driven promotion: OPA172 output on a ±12 V bay swings to the rails even when the caller
    # under-declares the net as ±3 V
    under = [LogicalNet("UNDER_DECLARED", [("A0", 6), ("A1", 1)], max_voltage_v=3.0, min_voltage_v=-3.0)]
    r_rail = router.route(under, tiles, bay_rails=rails)
    assert r_rail.allocations[0].resource == "HV_ABUS0"
    r_norail = router.route(under, tiles)
    assert r_norail.allocations[0].resource == "ABUS0"
    erc_bad = run_erc(BoardState(spec=spec, seated_tiles=tiles, bay_rails=rails, nets=under, routes=r_norail.allocations))
    codes = {e.code for e in erc_bad.errors}
    assert {"CROSSPOINT_OVERVOLTAGE", "CROSSPOINT_VNEG_LIMIT"} <= codes

    # Explicit HV_ANALOG low-R_on request on a ≤ ±6 V net
    low_r = router.route([LogicalNet("LOW_R", [("RC0", "T1"), ("A2", 1)], net_class="HV_ANALOG", max_voltage_v=1.0)], {})
    assert low_r.success and low_r.allocations[0].resource == "HV_ABUS0"
    assert low_r.allocations[0].r_series_ohm < 25.0  # vs. 130 Ohm over two CH446Q hops

    # Endpoint without an HV tap never silently falls back onto the ±6 V CH446Q matrix
    untapped = router.route([LogicalNet("NO_TAP", [("A0", 6), ("A1", 4)], max_voltage_v=10.0, min_voltage_v=-10.0)], tiles)
    assert not untapped.success
    assert "HV_ABUS" in untapped.failed_nets[0][1] and "A1.P4" in untapped.failed_nets[0][1]

    # Only 2 HV lanes: a third high-swing net is reported as HV_ABUS exhaustion
    three = [
        LogicalNet(f"HV_{i}", [("A0", p), ("A1", p)], max_voltage_v=12.0, min_voltage_v=-12.0)
        for i, p in enumerate((1, 6, 7))
    ]
    r3 = router.route(three, {"A0": TILE_LIBRARY["PASSIVE_RC_PAIR"], "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"]})
    assert len(r3.allocations) == 2
    assert any("HV_ABUS exhaustion" in reason for _, reason in r3.failed_nets)

    # ±15 V pads, beyond ADG1414 rating -> SWITCH_OVERVOLTAGE; beyond 67 mA -> SWITCH_OVERCURRENT
    hot = [LogicalNet("HOT", [("A0", 6), ("A1", 1)], est_current_ma=120.0, max_voltage_v=16.0, min_voltage_v=-16.0)]
    r_hot = router.route(hot, tiles, bay_rails=rails)
    assert r_hot.allocations[0].resource == "HV_ABUS0"
    erc_hot = run_erc(BoardState(spec=spec, seated_tiles=tiles, bay_rails=rails, nets=hot, routes=r_hot.allocations))
    hot_codes = {e.code for e in erc_hot.errors}
    assert {"SWITCH_OVERVOLTAGE", "SWITCH_OVERCURRENT"} <= hot_codes


def test_p07_virtual_bench_hv_lane_and_spice_backannotation():
    bench = VirtualBench()
    bench.place_tile("A0", "OPA172_OPAMP")
    bench.place_tile("A1", "PASSIVE_RC_PAIR")
    bench.set_rail("A0", "VPOS", 15.0)
    bench.set_rail("A0", "VNEG", -15.0)
    bench.set_rail("A0", "GND", 0.0)
    bench.connect_net(LogicalNet("AMP_OUT", [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], max_voltage_v=14.0, min_voltage_v=-14.0))
    bench.connect_net(LogicalNet("AMP_SUM", [("A0", 2), ("A1", 2)], max_voltage_v=1.0, min_voltage_v=-1.0))

    res = bench.energize()
    assert res["energized"], res
    alloc = {a.net_name: a for a in bench.last_routing.allocations}
    assert alloc["AMP_OUT"].resource == "HV_ABUS0"

    bench.de_energize()
    # Changing rails invalidates cached routing so lane choice is re-evaluated
    bench.set_rail("A0", "VPOS", 5.0)
    assert bench.last_routing is None

    exp = bench.export_spice_netlist()
    hv_exp = next(e for e in exp.net_exports if e.net_name == "AMP_OUT")
    assert hv_exp.resource == "HV_ABUS0"
    assert "ADG1414_HV" in hv_exp.spice_text or "HV_ABUS0" in hv_exp.spice_text


# ---------------------------------------------------------------------------
# Board profiles (ADR-002): Rev-1 stays frozen, 24-bay 9D + 9A + 6P target board
# ---------------------------------------------------------------------------


def test_board_profiles_rev1_unchanged_and_24_bay_layout():
    from virtual_bench.spec import (
        BOARD_PROFILES,
        PROFILE_REV1,
        PROFILE_TESSERA24,
        build_board_spec,
        build_default_board_spec,
    )

    assert set(BOARD_PROFILES) == {PROFILE_REV1, PROFILE_TESSERA24}
    rev1 = build_board_spec(PROFILE_REV1)
    legacy = build_default_board_spec()
    assert sorted(rev1.bays) == sorted(legacy.bays) == ["A0", "A1", "A2", "D0", "D1", "D2", "P0", "P1"]
    assert rev1.total_crosspoint_switches() == 596
    assert rev1.ch446q_ic_count() == 6
    assert rev1.adg1414_ic_count() == 4
    for bid, bay in legacy.bays.items():
        assert (bay.x_mm, bay.y_mm, bay.ina219_addr, bay.span_2u_partner) == (
            rev1.bays[bid].x_mm,
            rev1.bays[bid].y_mm,
            rev1.bays[bid].ina219_addr,
            rev1.bays[bid].span_2u_partner,
        )

    t24 = build_board_spec(PROFILE_TESSERA24)
    assert t24.zone_bays("DIGITAL") == [f"D{i}" for i in range(9)]
    assert t24.zone_bays("ANALOG") == [f"A{i}" for i in range(9)]
    assert t24.zone_bays("POWER") == [f"P{i}" for i in range(6)]
    assert t24.num_modules == 3
    # Each module is a Rev-1 bay group: same INA219 addresses per I2C segment, partners stay in-module.
    for bay in t24.bays.values():
        assert bay.module == int(bay.bay_id[1:]) // (2 if bay.zone == "POWER" else 3)
        if bay.span_2u_partner:
            assert t24.bays[bay.span_2u_partner].module == bay.module
    assert len({(b.module, b.ina219_addr) for b in t24.bays.values()}) == 24
    assert set(t24.rc_block_values) == set(t24.rc_blocks)

    with pytest.raises(ValueError):
        build_board_spec("nope")


def test_24_bay_cross_module_nets_route_and_pass_erc():
    from virtual_bench.spec import PROFILE_TESSERA24, build_board_spec

    bench = VirtualBench(build_board_spec(PROFILE_TESSERA24))
    bench.place_tile("D0", "RP2040_XIAO")
    bench.place_tile("D8", "BME280_I2C")
    bench.place_tile("A0", "OPA172_OPAMP")
    bench.place_tile("A8", "PASSIVE_RC_PAIR")
    for bay in ("D0", "D8"):
        bench.set_rail(bay, "VDD_DIG", 3.3)
        bench.set_rail(bay, "GND", 0.0)
    bench.set_rail("A0", "VPOS", 12.0)
    bench.set_rail("A0", "VNEG", -12.0)
    bench.set_rail("A0", "GND", 0.0)
    bench.connect_net(LogicalNet("SDA", [("D0", 1), ("D8", 1)], net_class="OPEN_DRAIN", max_voltage_v=3.3))
    bench.connect_net(LogicalNet("IN", [("D0", 8), ("A0", 3)], max_voltage_v=3.3))
    bench.connect_net(
        LogicalNet("OUT", [("A0", 6), ("A8", 1), ("SCOPE_CH9", "IN")], max_voltage_v=10.0, min_voltage_v=-10.0)
    )
    routing = bench.route_all()
    assert routing.success, routing.failed_nets
    res = {a.net_name: a.resource for a in routing.allocations}
    assert res["SDA"].startswith("OD_BUS")
    assert res["OUT"].startswith("HV_ABUS")
    report = bench.run_erc()
    assert report.passed, [e.code for e in report.errors]
    assert bench.energize()["energized"] is True
