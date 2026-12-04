"""Automated pytest suite verifying ERC, router, ngspice experiments, co-sim/fuzzer, and Verilog RTL."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from virtual_bench.bench_api import VirtualBench, run_agent_session_demo
from virtual_bench.erc import BoardState, run_erc
from virtual_bench.fuzzer import characterize_and_cosim, run_adaptive_fuzzer
from virtual_bench.router import AutoRouter, LogicalNet, benchmark_bus_sizing
from virtual_bench.spec import TILE_LIBRARY, build_default_board_spec, export_tile_library_json
from virtual_bench.spice_sim import (
    sim_i2c_switch_comparison,
    sim_opamp_matrix_parasitics,
    sim_psrr_ripple_replay,
)

ROOT = Path(__file__).resolve().parents[1]


def test_tile_library_and_json_export():
    assert len(TILE_LIBRARY) >= 8
    raw = export_tile_library_json()
    assert "OPA172_OPAMP" in raw and "BME280_I2C" in raw


def test_erc_guardrails():
    spec = build_default_board_spec()

    # 1. Overvoltage rail on 3.6V BME280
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

    # 2. Rail-to-GND short
    r2 = run_erc(
        BoardState(
            spec=spec,
            seated_tiles={"D0": TILE_LIBRARY["RP2040_XIAO"]},
            bay_rails={"D0": {"VDD_BAY": 3.3}},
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
            nets=[LogicalNet("CONTEND", [("D0", 3), ("D1", 4)])],
        )
    )
    assert not r4.passed
    assert any(e.code == "DIG_MULTI_DRIVER" for e in r4.errors)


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
    assert grid[(12, 3)] == 100.0
    assert grid[(16, 4)] == 100.0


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


def test_agent_session_demo():
    demo = run_agent_session_demo()
    assert demo["attempt_1_blocked"]["energized"] is False
    assert demo["attempt_2_energized"]["energized"] is True


def test_verilog_fpga_crossbar():
    rtl_top = ROOT / "rtl" / "fpga_crossbar.v"
    rtl_tb = ROOT / "rtl" / "tb_fpga_crossbar.v"
    with tempfile.TemporaryDirectory() as tmpdir:
        vvp_path = os.path.join(tmpdir, "sim.vvp")
        subprocess.run(
            ["iverilog", "-g2012", "-o", vvp_path, str(rtl_top), str(rtl_tb)],
            check=True,
            capture_output=True,
            text=True,
        )
        run = subprocess.run(["vvp", vvp_path], check=True, capture_output=True, text=True)
        assert "ALL FPGA CROSSBAR TESTS PASSED" in run.stdout
