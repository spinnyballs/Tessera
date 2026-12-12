"""Reproduce the twin numbers behind ADR-004 (24-bay build: one board vs. three modules).

Usage (from ``virtual-bench/``)::

    python scripts/adr004_board_build.py            # fabric scaling, cross-module nets, op-amp SPICE
    python scripts/adr004_board_build.py --fpga     # also sweep the FPGA crossbar width in yosys

Needs ngspice for the op-amp section and ``yosys`` or ``yowasp-yosys`` for ``--fpga``.
Every number is a twin estimate; see ADR-004 for what each one does and does not model.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from virtual_bench.design_ir import parse_spice_design  # noqa: E402
from virtual_bench.design_map import map_design  # noqa: E402
from virtual_bench.partitioner import partition_design  # noqa: E402
from dataclasses import replace  # noqa: E402

from virtual_bench.spec import (  # noqa: E402
    BACKPLANE_LANES,
    PROFILE_TESSERA24_MODULAR,
    BoardSpec,
    _build_bays,
    build_board_spec,
    build_hierarchical_board_spec,
)

FIXTURES = ROOT / "tests" / "fixtures"
DESIGNS = {
    "dual_fan": (ROOT.parent / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir", []),
    "two_stage_buck": (FIXTURES / "two_stage_buck.cir", []),
    "sensor_mcu_adc": (FIXTURES / "sensor_mcu_adc.cir", []),
    "buck_opamp": (FIXTURES / "buck_opamp.cir", [FIXTURES / "opamp_macro.lib"]),
}


def flat_spec(n_modules: int) -> BoardSpec:
    """Rev-1 fabric scaled by ``n_modules`` on one shared (flat) matrix, like the provisional tessera-24."""
    n = n_modules
    return BoardSpec(
        name=f"flat x{n}",
        num_analog_buses=12 * n,
        num_od_buses=2 * n,
        num_bridge_lines=4 * n,
        bays=_build_bays(n),
        rc_blocks=[f"RC{i}" for i in range(2 * n)],
        scope_channels=[f"SCOPE_CH{i}" for i in range(1, 4 * n + 1)],
        awg_channels=[f"AWG{i}" for i in range(1, 2 * n + 1)],
        num_hv_abus=2 * n,
        hv_abus_instruments=[f"SCOPE_CH{4 * m + c}" for m in range(n) for c in (1, 2)]
        + [f"AWG{2 * m + 1}" for m in range(n)],
        num_modules=n,
    )


def fabric_scaling() -> None:
    print("\n== Flat (one shared matrix) fabric vs. board size ==")
    print("bays  crosspoints  CH446Q  ADG1414  ABUS_idle_pF  BRIDGE_idle_pF  HV_idle_pF  pin_off_pF")
    for n in (1, 3, 6, 12):
        s = flat_spec(n)
        print(
            f"{8 * n:4d}  {s.total_crosspoint_switches():11d}  {s.ch446q_ic_count():6d}  {s.adg1414_ic_count():7d}  "
            f"{s.bus_shunt_capacitance_pf('ABUS0', []):12.0f}  {s.bus_shunt_capacitance_pf('BRIDGE0', []):14.0f}  "
            f"{s.bus_shunt_capacitance_pf('HV_ABUS0', []):10.0f}  {s.pin_off_fabric_capacitance_pf('A0', 1, []):10.0f}"
        )


def _module_of(ep, spec: BoardSpec):
    s = str(ep if isinstance(ep, str) else ep[0])
    m = re.match(r"([DAP]\d+)", s)
    if m and m.group(1) in spec.bays:
        return spec.bays[m.group(1)].module
    m = re.match(r"(RC|SCOPE_CH|AWG)(\d+)", s)
    if m:
        i = int(m.group(2))
        return {"RC": i // 2, "SCOPE_CH": (i - 1) // 4, "AWG": (i - 1) // 2}[m.group(1)]
    return None


def _load(name: str):
    path, libs = DESIGNS[name]
    files = {path.name: path.read_text(encoding="utf-8")}
    for lib in libs:
        files[lib.name] = lib.read_text(encoding="utf-8")
    return map_design(parse_spice_design(path.name, files))


def cross_module_nets() -> None:
    from virtual_bench.bench_api import VirtualBench
    from virtual_bench.placer import apply_placement

    print("\n== Reference designs: flat placer vs. hierarchical (module-aware) board ==")
    for name in DESIGNS:
        dmap = _load(name)
        flat = build_board_spec("tessera-24")
        p24 = partition_design(dmap, flat)
        total = crossing = 0
        for sc in p24.subccts:
            for net in sc.placement.nets:
                total += 1
                mods = {_module_of(e, flat) for e in net.get("endpoints", [])} - {None}
                crossing += len(mods) > 1
        print(f"{name}: flat tessera-24 placer spreads parts: {crossing}/{total} nets would cross modules")
        for n_lanes in (6, 8, 12):
            spec = build_hierarchical_board_spec(3, replace(BACKPLANE_LANES, num_abus=n_lanes),
                                                 profile_id=PROFILE_TESSERA24_MODULAR)
            p = partition_design(dmap, spec)
            local = glob = inst = 0
            for sc in p.subccts:
                bench = VirtualBench(spec)
                apply_placement(bench, sc.placement)
                for a in bench.route_all().allocations:
                    if spec.is_global_lane(a.resource):
                        glob += 1
                        inst += any(b.endpoint in spec.scope_channels + spec.awg_channels + ["DMM_SMU"]
                                    for b in a.branches)
                    else:
                        local += 1
            print(f"    {n_lanes:2d} global ABUS lanes: feasible={p.feasible}, {len(p.subccts)} Sub-CCT(s), "
                  f"{local} local nets, {glob} on global lanes ({inst} of them instrument taps)")


def hierarchical_counts() -> None:
    print("\n== Hierarchical 24-bay fabric vs. global lane count ==")
    for n_lanes in (8, 12, 16):
        s = build_hierarchical_board_spec(3, replace(BACKPLANE_LANES, num_abus=n_lanes))
        print(f"{n_lanes:2d} lanes: {s.total_crosspoint_switches()} crosspoints, {s.ch446q_ic_count()} CH446Q, "
              f"{s.adg1414_ic_count()} ADG1414, module ABUS idle {s.bus_shunt_capacitance_pf('ABUS0', []):.0f} pF, "
              f"global lane idle {s.bus_shunt_capacitance_pf('ABUS_G0', []):.0f} pF (backplane)")
    for n in (6, 12):
        s = build_hierarchical_board_spec(n, BACKPLANE_LANES)
        print(f"{8 * n} bays hierarchical (8 lanes): {s.ch446q_ic_count()} CH446Q, {s.adg1414_ic_count()} ADG1414, "
              f"global lane idle {s.bus_shunt_capacitance_pf('ABUS_G0', []):.0f} pF")


def opamp_parasitics() -> None:
    from virtual_bench.spice_sim import sim_opamp_matrix_parasitics

    xmod = build_board_spec("rev1")
    # Cross-module lane estimate: three module stubs (8 pF trace + inactive CH446Q C_oss each),
    # ~16 pF of backplane trace and ~3 pF of connector contacts, folded into the trace term.
    xmod.abus_trace_c_pf = 55.0
    xmod.bridge_trace_c_pf = 57.0
    print("\n== 10x op-amp with a matrix-routed loop (sim_opamp_matrix_parasitics) ==")
    for label, spec in (("rev1 module", build_board_spec("rev1")), ("flat tessera-24", build_board_spec("tessera-24")),
                        ("tessera-24-modular (local loop, scope on a global lane)",
                         build_board_spec(PROFILE_TESSERA24_MODULAR)),
                        ("cross-module lane (est.)", xmod)):
        r = sim_opamp_matrix_parasitics(spec=spec)
        sp = r["sourced_parasitics"]
        cases = {c["rf_ohm"]: c["matrix"] for c in r["cases"]}
        c10 = cases[10000]
        print(
            f"{label}: sum node {sp['sum_node_c_total_pf']} pF, out node {sp['out_node_c_total_pf']} pF; "
            f"Rf=10k peaking {c10['peaking_db']} dB, overshoot {c10['overshoot_pct']} %"
        )


def fpga_sweep() -> None:
    yosys = shutil.which("yosys") or shutil.which("yowasp-yosys")
    if not yosys:
        print("\n(no yosys / yowasp-yosys: skipping FPGA sweep)")
        return
    print("\n== FPGA crossbar width sweep (synth_ice40, LUT / DFF / BRAM) ==")
    rows = []
    for n in (8, 12, 16, 20, 24):
        with tempfile.TemporaryDirectory() as tmp:
            stat = Path(tmp) / "stat.txt"
            cmd = (
                "read_verilog -lib +/ice40/cells_sim.v; read_verilog rtl/fpga_crossbar.v; "
                f"chparam -set N_PINS {n} fpga_crossbar; hierarchy -check -top fpga_crossbar; "
                f"synth_ice40 -top fpga_crossbar -device hx -noabc9; tee -q -o {stat.name} stat"
            )
            # yowasp tools cannot write absolute paths outside cwd: run in tmp with the RTL copied in
            (Path(tmp) / "rtl").mkdir()
            shutil.copy(ROOT / "rtl" / "fpga_crossbar.v", Path(tmp) / "rtl" / "fpga_crossbar.v")
            subprocess.run([yosys, "-q", "-p", cmd], cwd=tmp, check=True, capture_output=True)
            lut = dff = bram = 0
            for line in stat.read_text().splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1].startswith("SB_"):
                    cnt = int(parts[0]) if parts[0].isdigit() else 0
                    if parts[-1] == "SB_LUT4":
                        lut = cnt
                    elif parts[-1].startswith("SB_DFF"):
                        dff += cnt
                    elif parts[-1] == "SB_RAM40_4K":
                        bram = cnt
            rows.append((n, lut, dff, bram))
            print(f"N_PINS={n:3d}: {lut} LUT4, {dff} DFF, {bram} BRAM")
    # quadratic fit through N = 8, 16, 24 (the select mux grows with N^2)
    (n1, l1, _, _), (n2, l2, _, _), (n3, l3, _, _) = rows[0], rows[2], rows[4]
    c = ((l3 - l2) / (n3 - n2) - (l2 - l1) / (n2 - n1)) / (n3 - n1)
    b = (l2 - l1) / (n2 - n1) - c * (n1 + n2)
    a = l1 - b * n1 - c * n1 * n1
    for n in (72, 144, 288):
        print(f"extrapolated N_PINS={n}: ~{a + b * n + c * n * n:,.0f} LUT4")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fpga", action="store_true", help="also run the yosys crossbar-width sweep")
    ap.add_argument("--no-spice", action="store_true", help="skip the ngspice op-amp section")
    args = ap.parse_args()
    fabric_scaling()
    hierarchical_counts()
    cross_module_nets()
    if not args.no_spice:
        opamp_parasitics()
    if args.fpga:
        fpga_sweep()


if __name__ == "__main__":
    main()
