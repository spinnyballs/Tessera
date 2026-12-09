"""Run all Track A simulations, benchmarks, and RTL checks, and export consolidated JSON."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from virtual_bench.bench_api import VirtualBench, run_agent_session_demo
from virtual_bench.erc import BoardState, run_erc
from virtual_bench.fuzzer import benchmark_adaptive_fuzzer, characterize_and_cosim
from virtual_bench.router import AutoRouter, LogicalNet, benchmark_bus_sizing
from virtual_bench.spec import SWITCH_MODELS, TILE_LIBRARY, build_default_board_spec
from virtual_bench.spice_backannotate import export_routing_to_spice
from virtual_bench.spice_sim import (
    sim_i2c_switch_comparison,
    sim_opamp_matrix_parasitics,
    sim_psrr_ripple_replay,
)


def run_fpga_pnr_timing_gate() -> dict:
    """Run the P0.7 iCE40HX4K-TQ144 nextpnr + icetime gate (rtl/pnr_timing_check.py)."""
    spec_obj = importlib.util.spec_from_file_location("pnr_timing_check", ROOT / "rtl" / "pnr_timing_check.py")
    assert spec_obj is not None and spec_obj.loader is not None
    gate = importlib.util.module_from_spec(spec_obj)
    spec_obj.loader.exec_module(gate)
    metrics = gate.run_flow()
    failures = gate.check_metrics(metrics)
    metrics["passed"] = not failures
    metrics["failures"] = failures
    if failures:
        raise RuntimeError(f"FPGA PnR/timing gate failed: {failures}")
    return metrics


def run_yosys_ice40_synth() -> dict:
    """Run Yosys synth_ice40 on rtl/fpga_crossbar.v and return verified cell/IO statistics."""
    yosys_bin = shutil.which("yosys") or shutil.which("yowasp-yosys")
    if not yosys_bin:
        raise RuntimeError("Neither 'yosys' nor 'yowasp-yosys' found on PATH.")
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
        subprocess.run(
            [yosys_bin, "-q", "-p", cmd],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=True,
            creationflags=creationflags,
        )
        with open(stat_path, "r", encoding="utf-8") as f:
            raw = json.load(f)

    top_mod = raw["modules"]["\\fpga_crossbar"]
    cells = top_mod["num_cells_by_type"]
    dff_total = sum(v for k, v in cells.items() if k.startswith("SB_DFF"))
    return {
        "creator": raw.get("creator", ""),
        "target_fpga": "Lattice iCE40HX4K-TQ144 (3520 LUTs, 20 BRAMs, 96 IOs)",
        "total_ios": int(top_mod["num_port_bits"]),
        "sb_io": int(cells.get("SB_IO", 0)),
        "sb_ram40_4k": int(cells.get("SB_RAM40_4K", 0)),
        "sb_lut4": int(cells.get("SB_LUT4", 0)),
        "sb_dff_total": int(dff_total),
        "sb_carry": int(cells.get("SB_CARRY", 0)),
        "unmapped_memories": int(top_mod["num_memories"]),
        "cells_by_type": cells,
    }


def run_verilog_crossbar() -> dict:
    """Compile and execute the Verilog FPGA crossbar testbench via iverilog + vvp + Yosys stats."""
    rtl_top = ROOT / "rtl" / "fpga_crossbar.v"
    rtl_tb = ROOT / "rtl" / "tb_fpga_crossbar.v"
    with tempfile.TemporaryDirectory(prefix="vbench_rtl_") as tmpdir:
        vvp_path = os.path.join(tmpdir, "sim_crossbar.vvp")
        trace_path = os.path.join(tmpdir, "fpga_trace.json")

        cproc = subprocess.run(
            ["iverilog", "-g2012", "-Wall", "-o", vvp_path, str(rtl_top), str(rtl_tb)],
            capture_output=True,
            text=True,
            check=True,
        )
        rproc = subprocess.run(
            ["vvp", vvp_path, f"+TRACE_OUT={trace_path}"],
            capture_output=True,
            text=True,
            check=True,
        )
        with open(trace_path, "r", encoding="utf-8") as f:
            trace_data = json.load(f)
        trace_data["stdout_lines"] = [ln.strip() for ln in rproc.stdout.splitlines() if ln.strip()]
        trace_data["compile_warnings"] = cproc.stderr.strip()
        trace_data["yosys_ice40_synth"] = run_yosys_ice40_synth()
        return trace_data


def build_preset_board_scenarios() -> dict:
    """Route and ERC-check canonical presets for the interactive architecture view."""
    spec = build_default_board_spec()

    def eval_preset(preset_key: str, name: str, tiles: dict, rails: dict, nets: list) -> dict:
        router = AutoRouter(spec)
        t_objs = {bid: TILE_LIBRARY[pid] for bid, pid in tiles.items()}
        rres = router.route(nets, t_objs, bay_rails=rails)
        erc = run_erc(
            BoardState(
                spec=spec,
                seated_tiles=t_objs,
                bay_rails=rails,
                nets=nets,
                routes=rres.allocations,
            )
        )
        spice_backannotation = None
        if rres.success and erc.passed:
            spice_exp = export_routing_to_spice(
                rres,
                spec,
                seated_tiles=t_objs,
                top_subckt_name=f"tessera_preset_{preset_key}",
            )
            spice_backannotation = {
                "top_subckt_name": spice_exp.top_subckt_name,
                "ports": spice_exp.ports,
                "port_map": spice_exp.port_map,
                "ref_port": spice_exp.ref_port,
                "num_nets": len(spice_exp.net_exports),
                "spice_text": spice_exp.spice_text,
            }
        return {
            "name": name,
            "tiles": tiles,
            "rails": rails,
            "routing_success": rres.success,
            "failed_nets": rres.failed_nets,
            "erc_passed": erc.passed,
            "erc_errors": [e.__dict__ for e in erc.errors],
            "erc_warnings": [w.__dict__ for w in erc.warnings],
            "allocations": [
                {
                    "net_name": a.net_name,
                    "resolved_class": a.resolved_class,
                    "resource": a.resource,
                    "switches_used": a.switches_used,
                    "r_series_ohm": a.r_series_ohm,
                    "c_total_pf": a.c_total_pf,
                    "c_bus_shunt_pf": a.c_bus_shunt_pf,
                    "l_series_nh": a.l_series_nh,
                    "t_pd_ns": a.t_pd_ns,
                    "branches": [b.to_dict() for b in a.branches],
                    "endpoints": [list(ep) for ep in next(n for n in nets if n.name == a.net_name).endpoints],
                }
                for a in rres.allocations
            ],
            "spice_backannotation": spice_backannotation,
        }

    presets = {
        "mixed_sensor_amp": eval_preset(
            "mixed_sensor_amp",
            "MCU + BME280 I2C + 10x OPA172 Pre-Amp (Healthy)",
            tiles={
                "D0": "RP2040_XIAO",
                "D1": "BME280_I2C",
                "A0": "OPA172_OPAMP",
                "A1": "PASSIVE_RC_PAIR",
            },
            rails={
                "D0": {"VDD_DIG": 3.3, "GND": 0.0},
                "D1": {"VDD_DIG": 3.3, "GND": 0.0},
                "A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0},
            },
            nets=[
                LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], max_voltage_v=3.3),
                LogicalNet("I2C_SCL", [("D0", 2), ("D1", 2)], max_voltage_v=3.3),
                LogicalNet("SIG_DAC_TO_AMP", [("D0", 8), ("A0", 3), ("AWG1", "OUT")], max_voltage_v=3.3),
                LogicalNet("AMP_OUT", [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], max_voltage_v=10.0, min_voltage_v=-10.0),
                LogicalNet("AMP_SUM_NODE", [("A0", 2), ("A1", 2), ("A1", 3)], max_voltage_v=5.0, min_voltage_v=-5.0),
                LogicalNet("AMP_RG_GND", [("A1", 4), ("GND", "RAIL")], net_class="RAIL", max_voltage_v=0.0, min_voltage_v=0.0),
            ],
        ),
        "closed_loop_buck": eval_preset(
            "closed_loop_buck",
            "Closed-Loop Buck + Shunt Sense + MCU Telemetry",
            tiles={
                "D0": "RP2040_XIAO",
                "D1": "ADS1115_ADC",
                "A0": "INA219_CSA",
                "P0": "TPS5430_BUCK",
                "P1": "SHUNT_100MOHM",
            },
            rails={
                "D0": {"VDD_DIG": 3.3, "GND": 0.0},
                "D1": {"VDD_DIG": 3.3, "GND": 0.0},
                "A0": {"VPOS": 3.3, "GND": 0.0},
                "P0": {"VIN_PWR": 12.0, "PGND": 0.0},
                "P1": {"PGND": 0.0},
            },
            nets=[
                LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], max_voltage_v=3.3),
                LogicalNet("I2C_SCL", [("D0", 2), ("D1", 2)], max_voltage_v=3.3),
                LogicalNet("BUCK_SW_TO_SHUNT", [("P0", 2), ("P1", 1)], est_current_ma=2200.0, max_voltage_v=12.0),
                LogicalNet("SHUNT_TO_LOAD", [("P1", 2), ("ELOAD", "IN")], est_current_ma=2200.0, max_voltage_v=5.5),
                LogicalNet("CSA_SHUNT_P", [("P1", 5), ("A0", 3)], max_voltage_v=5.5),
                LogicalNet("CSA_SHUNT_N", [("P1", 6), ("A0", 4)], max_voltage_v=5.5),
                LogicalNet("CSA_TO_ADC", [("A0", 1), ("D1", 7), ("SCOPE_CH1", "IN")], max_voltage_v=3.3),
                LogicalNet("MCU_EN_BUCK", [("D0", 8), ("P0", 5)], max_voltage_v=3.3),
            ],
        ),
        "fault_overvoltage": eval_preset(
            "fault_overvoltage",
            "ERC Safety Block: 12V Rail on 3.3V BME280 Sensor",
            tiles={"D0": "RP2040_XIAO", "D1": "BME280_I2C"},
            rails={
                "D0": {"VDD_DIG": 3.3, "GND": 0.0},
                "D1": {"VDD_DIG": 12.0, "GND": 0.0},
            },
            nets=[
                LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], max_voltage_v=3.3),
                LogicalNet("I2C_SCL", [("D0", 2), ("D1", 2)], max_voltage_v=3.3),
            ],
        ),
        "fault_crosspoint_current": eval_preset(
            "fault_crosspoint_current",
            "ERC Safety Block: 800mA Power Load Routed via CH446Q",
            tiles={"A0": "OPA172_OPAMP", "A1": "PASSIVE_RC_PAIR"},
            rails={"A0": {"VPOS": 5.0, "VNEG": -5.0, "GND": 0.0}},
            nets=[
                LogicalNet("HEAVY_COIL", [("A0", 6), ("A1", 1)], est_current_ma=800.0, max_voltage_v=5.0),
            ],
        ),
        "fault_dig_contention": eval_preset(
            "fault_dig_contention",
            "ERC Safety Block: Two Push-Pull DIG_OUT Fighting on FPGA Net",
            tiles={"D0": "RP2040_XIAO", "D1": "MCP3202_SPI_ADC"},
            rails={
                "D0": {"VDD_DIG": 3.3, "GND": 0.0},
                "D1": {"VDD_DIG": 3.3, "GND": 0.0},
            },
            nets=[
                LogicalNet("BAD_CONTENTION", [("D0", 3), ("D1", 4)], max_voltage_v=3.3),
            ],
        ),
    }
    return presets


def main() -> None:
    t0 = time.time()
    print("[1/7] Running graph router Monte Carlo bus-sizing benchmark (25 circuits x 50 placements)...")
    bus_bench = benchmark_bus_sizing(trials_per_circuit=50)
    print(f"      Sweet spot: {bus_bench['recommended_sweet_spot']}")

    print("[2/7] Evaluating preset board topologies & ERC safety guardrails...")
    presets = build_preset_board_scenarios()

    print("[3/7] Running ngspice Exp 1: Op-Amp CH446Q summing-node parasitics across Rf...")
    opamp_exp = sim_opamp_matrix_parasitics()
    for c in opamp_exp["cases"]:
        print(
            f"      Rf={c['rf_ohm']:>6} Ohm | DC err={c['dc_gain_error_db']:>4.2f} dB "
            f"| Matrix peak={c['matrix']['peaking_db']:>5.2f} dB, ov={c['matrix']['overshoot_pct']:>5.1f}%, "
            f"settled={c['matrix']['settled']} | safe={c['safe_for_matrix']}"
        )

    print("[4/7] Running ngspice Exp 2: I2C CH446Q vs. SN74CB3Q FET bus switches (30%-70%, MCU + sensor ACK)...")
    i2c_exp = sim_i2c_switch_comparison()
    for sc in i2c_exp["scenarios"]:
        print(
            f"      {sc['mode']}: CH446Q(tr30-70={sc['CH446Q']['t_rise_30_70_ns']}ns, VOL_mcu={sc['CH446Q']['v_ol_mcu_v']}V, VOL_ack={sc['CH446Q']['v_ol_sensor_ack_v']}V, pass={sc['CH446Q']['passes_i2c_spec']}) "
            f"vs CB3Q(tr30-70={sc['CB3Q']['t_rise_30_70_ns']}ns, VOL_mcu={sc['CB3Q']['v_ol_mcu_v']}V, VOL_ack={sc['CB3Q']['v_ol_sensor_ack_v']}V, pass={sc['CB3Q']['passes_i2c_spec']})"
        )

    print("[5/7] Running ngspice Exp 3: Stage-1 Settled Buck Ripple -> Stage-2 AWG/Bias-T & PSRR Replay...")
    psrr_exp = sim_psrr_ripple_replay()
    print(
        f"      Stage1 ripple={psrr_exp['stage1_ripple_vpp_mv']}mVpp (drift={psrr_exp['stage1_startup_drift_mv']}mV) | "
        f"AWG+Bias-T atten={psrr_exp['awg_biast_attenuation_db']}dB | RC drop={psrr_exp['rc_filter_dc_drop_mv']}mV | "
        f"Raw={psrr_exp['injected_raw_output_noise_mvpp']}mVpp -> RC Filtered={psrr_exp['filtered_output_noise_mvpp']}mVpp ({psrr_exp['attenuation_db']} dB)"
    )

    print("[6/7] Running 2-port impedance-corrected co-sim + target-agnostic adaptive ngspice fuzzer...")
    cosim_exp = characterize_and_cosim()
    print(
        f"      Co-Sim max error: Naive={cosim_exp['naive_max_complex_error_pct']}% vs "
        f"2-Port Corrected={cosim_exp['cosim_max_complex_error_pct']}%"
    )
    fuzz_exp = benchmark_adaptive_fuzzer()
    print(
        f"      Adaptive Fuzzer: True I_crit={fuzz_exp['true_icrit_a']}A (knee={fuzz_exp['true_knee_a']}A) | "
        f"Uniform err={fuzz_exp['uniform_error_ma']}mA vs Adaptive err={fuzz_exp['adaptive_error_ma']}mA | "
        f"Knee zoom concentration={fuzz_exp['zoom_knee_concentration_pct']}%"
    )

    print("[7/7] Running Verilog FPGA crossbar + contention cutoff + BRAM LA + agent demo...")
    rtl_res = run_verilog_crossbar()
    rtl_res["nextpnr_ice40_pnr_timing"] = run_fpga_pnr_timing_gate()
    agent_demo = run_agent_session_demo()

    out_dir = ROOT / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "benchmark_results.json"

    payload = {
        "generated_at_epoch": time.time(),
        "elapsed_sec": round(time.time() - t0, 2),
        "switch_models": {k: vars(v) for k, v in SWITCH_MODELS.items()},
        "tile_library": {k: v.to_dict() for k, v in TILE_LIBRARY.items()},
        "bus_sizing_benchmark": bus_bench,
        "preset_boards": presets,
        "opamp_parasitics": opamp_exp,
        "i2c_comparison": i2c_exp,
        "psrr_ripple_replay": psrr_exp,
        "impedance_cosim": cosim_exp,
        "adaptive_fuzzing": fuzz_exp,
        "fpga_rtl_trace": rtl_res,
        "agent_demo": agent_demo,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    print(f"Done in {payload['elapsed_sec']}s -> wrote {out_path}")


if __name__ == "__main__":
    main()
