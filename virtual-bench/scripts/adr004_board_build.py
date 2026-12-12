"""Reproduce the twin numbers behind ADR-004 (24-bay build: one board vs. three modules).

Usage (from ``virtual-bench/``)::

    python scripts/adr004_board_build.py            # fabric scaling, cross-module nets, op-amp SPICE
    python scripts/adr004_board_build.py --fpga     # also sweep the FPGA crossbar width in yosys
    python scripts/adr004_board_build.py --ina      # also run the dual-fan INA offset check (~6 min of ngspice)

The "research re-run" sections (lane count, path stacking, path R and C, self-test hardware) apply the
fabric rules from docs/designs/fabric-rules (force/sense rule, ``StackPolicy``, per-board calibration)
to both 24-bay builds: ``tessera-24-modular`` (B) and ``tessera-24-a4`` (A').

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

from virtual_bench.router import AutoRouter, LogicalNet, StackPolicy  # noqa: E402
from virtual_bench.spec import (  # noqa: E402
    A4_LANES,
    BACKPLANE_LANES,
    PROFILE_TESSERA24_A4,
    PROFILE_TESSERA24_MODULAR,
    TILE_LIBRARY,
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


#: The two module-style 24-bay builds (ADR-004): label, profile, global-lane preset.
BUILDS = (
    ("B modular", PROFILE_TESSERA24_MODULAR, BACKPLANE_LANES),
    ("A' one A4", PROFILE_TESSERA24_A4, A4_LANES),
)
STACK_PRESETS = ("off", "dc", "all")


def build_24(profile: str, n_lanes: int | None = None) -> BoardSpec:
    """A 24-bay profile, with the global analog lane count changed for the two module-style builds."""
    spec = build_board_spec(profile)
    if spec.global_lanes is not None and n_lanes is not None and n_lanes != spec.global_lanes.num_abus:
        spec.global_lanes = replace(spec.global_lanes, num_abus=n_lanes)
    return spec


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
        for n_lanes in (6, 8, 12, 16):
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
        print(f"{8 * n} bays hierarchical ({BACKPLANE_LANES.num_abus} lanes): {s.ch446q_ic_count()} CH446Q, {s.adg1414_ic_count()} ADG1414, "
              f"global lane idle {s.bus_shunt_capacitance_pf('ABUS_G0', []):.0f} pF")


def lane_count_table() -> None:
    """Fabric size against the global lane count, with each build's lane capacitance."""
    print("\n== Research re-run 1: global lane count (both builds share the switch counts) ==")
    print("lanes  crosspoints  CH446Q  chips/pin  ADG1414  lane_idle_pF(B)  lane_idle_pF(A')  HV_lane_idle_pF(B/A')")
    for n in (6, 8, 10, 12, 14, 16, 18, 20, 24):
        b, a = (build_24(prof, n) for _, prof, _ in BUILDS)
        n_bus = max(nb for bank, _, nb in b._hier_planes() if bank.endswith("_FULL"))
        print(f"{n:5d}  {b.total_crosspoint_switches():11d}  {b.ch446q_ic_count():6d}  {-(-n_bus // 8):9d}  {b.adg1414_ic_count():7d}  "
              f"{b.bus_shunt_capacitance_pf('ABUS_G0', []):15.0f}  {a.bus_shunt_capacitance_pf('ABUS_G0', []):16.0f}  "
              f"{b.bus_shunt_capacitance_pf('HV_ABUS_G0', []):.0f} / {a.bus_shunt_capacitance_pf('HV_ABUS_G0', []):.0f}")
    print("(CH446Q are 8x16, so the chip count steps at 9, 13, 17 and 21 global lanes. chips/pin = chips that hang "
          "on every analog pin of a module (16 local lanes + the global ones, 8 per chip): the twin does not "
          "model that pin loading, so its overshoot numbers are optimistic above 16 lanes. The lane idle C drops "
          "at 14+ only because the packing turns the chips and fewer of them hang on one lane.)")


def _pack(n_ports: int, n_buses: int) -> int:
    """CH446Q (8x16) chips for one crosspoint plane, as ``BoardSpec.ch446q_ic_count`` packs it."""
    if n_ports <= 0 or n_buses <= 0:
        return 0
    up = lambda a, b: -(-a // b)  # noqa: E731
    return min(up(n_ports, 16) * up(n_buses, 8), up(n_ports, 8) * up(n_buses, 16))


def selftest_hardware() -> None:
    """Extra ports and chips for the research hardware asks (fabric-rules §5).

    - Kelvin sense for the DMM/SMU: one more instrument port on every global analog lane.
    - Golden reference resistor (two terminals on reserved crosspoints) so the fabric self-test
      needs no external meter: one on the instrument plane. Build B's modules must also self-test
      alone (Rev-1 is module 1), so B carries one more per module on the module's own plane.
    The twin's instrument plane counts scope + AWG ports only; this count also adds the DMM force
    and GND taps that the router already uses, so the "today" row is the honest baseline.
    """
    print("\n== Research re-run 4: Kelvin sense tap and golden reference resistor ==")
    print("build        lanes  case                                   inst_ports  module_ports  CH446Q  crosspoints")
    for label, prof, _ in BUILDS:
        per_module_ref = 2 if prof == PROFILE_TESSERA24_MODULAR else 0
        for n in (8, 12, 16, 20):
            spec = build_24(prof, n)
            planes = spec._hier_planes()
            base_inst = len(spec.scope_channels) + len(spec.awg_channels)
            cases = (
                ("twin today (scope + AWG ports only)", base_inst, 0),
                ("+ DMM force and GND taps (already routed)", base_inst + 2, 0),
                ("+ Kelvin sense + golden reference", base_inst + 2 + 1 + 2, per_module_ref),
            )
            for name, inst_ports, extra_mod in cases:
                chips = xpts = 0
                mod_ports = 0
                for bank, ports, n_bus in planes:
                    if bank.endswith("_INST"):
                        k = inst_ports
                    elif bank.endswith("_FULL"):
                        k = len(ports) + extra_mod
                        mod_ports = k
                    else:
                        k = len(ports)
                    chips += _pack(k, n_bus)
                    xpts += k * n_bus
                print(f"{label:11s}  {n:5d}  {name:38s} {inst_ports:10d}  {mod_ports:12d}  {chips:6d}  {xpts:11d}")
    print("(per-module golden resistors in B: 2 more ports on a 28-port plane, inside the chips already there)")


def _s2(dmap, spec):
    """The dual-fan INA Sub-CCT (the largest one in the repo) partitioned for ``spec``."""
    part = partition_design(dmap, spec)
    return part, next((s for s in part.subccts if any(r.startswith("XINA") for r in s.refs)), None)


def stacking_lane_use() -> None:
    """Dual-fan S2 lane use for each build, lane count and stacking preset (fabric-rules §2)."""
    from virtual_bench.bench_api import VirtualBench
    from virtual_bench.placer import apply_placement

    print("\n== Research re-run 2: dual-fan S2 lane use with path stacking ==")
    print("build        lanes  preset  fits  lanes_used  global_used(inst)  stacked                         spare")
    dmap = _load("dual_fan")
    rows = [("flat 24", "tessera-24", None)] + [(lab, prof, n) for lab, prof, _ in BUILDS for n in (8, 12, 16)]
    for label, prof, n in rows:
        spec = build_24(prof, n)
        part, sc = _s2(dmap, spec)
        inst_names = spec.scope_channels + spec.awg_channels + ["DMM_SMU"]
        for preset in STACK_PRESETS:
            bench = VirtualBench(spec, stack_policy=StackPolicy.from_preset(preset))
            apply_placement(bench, sc.placement)
            res = bench.route_all()
            lanes = {b for a in res.allocations for b in a.buses_allocated
                     if not b.startswith(("FPGA", "RAIL_"))}
            glob = [a for a in res.allocations if spec.is_global_lane(a.resource)]
            inst = sum(any(b.endpoint in inst_names for b in a.branches) for a in glob)
            g_lanes = {b for a in res.allocations for b in a.buses_allocated if spec.is_global_lane(b)}
            stacked = ", ".join(f"{a.net_name} x{a.paths}" for a in res.allocations if a.stack_buses)
            n_stacked = sum(1 for a in res.allocations if a.stack_buses)
            if n_stacked > 3:
                stacked = f"{n_stacked} nets"
            spare = res.spare_lanes
            print(f"{label:11s}  {str(n or '-'):>5s}  {preset:6s}  {str(bool(sc.fits and res.success)):5s} "
                  f"{len(lanes):10d}  {len(g_lanes):2d} ({inst})             {stacked or '-':30s}  "
                  f"local {spare.get('local', 0)}, bridge {spare.get('bridge', 0)}, global {spare.get('global', 0)}")


def path_r_c() -> None:
    """R and C of one net with 1, 2 and 3 parallel paths: local, cross-module and instrument tap."""
    print("\n== Research re-run 3: path R and C with 1 / 2 / 3 parallel paths (2-endpoint net) ==")
    print("build        net                      R_ohm (1/2/3)        node_C_pF (1/2/3)     R*C_ns (1/2/3)")
    tile = TILE_LIBRARY["OPA172_OPAMP"]
    for label, prof in (("Rev-1", "rev1"), ("flat 24", "tessera-24")) + tuple((lab, p) for lab, p, _ in BUILDS):
        spec = build_board_spec(prof)
        ana = [b for b in spec.bays if b.startswith("A")]
        far = ana[-1]
        tiles = {"A0": tile, "A1": tile, far: tile}
        nets = [("local, same module", [("A0", 6), ("A1", 3)])]
        if spec.num_modules > 1:
            nets.append(("cross-module", [("A0", 6), (far, 3)]))
        nets.append(("scope tap", [("A0", 6), ("SCOPE_CH1", "IN")]))
        nets.append(("DMM/SMU feed", [("A0", 3), ("DMM_SMU", "HI")]))
        for name, eps in nets:
            rs, cs = [], []
            for paths in (1, 2, 3):
                router = AutoRouter(spec, stack_policy=StackPolicy.from_preset("off"))
                res = router.route([LogicalNet("N", eps, max_voltage_v=3.3, stack=paths)], tiles)
                a = res.allocations[0]
                rs.append(a.r_series_ohm)
                cs.append(a.c_total_pf)
            print(f"{label:11s}  {name:22s}  {rs[0]:5.0f} / {rs[1]:3.0f} / {rs[2]:3.0f}    "
                  f"{cs[0]:5.0f} / {cs[1]:4.0f} / {cs[2]:4.0f}    "
                  + " / ".join(f"{r * c * 1e-3:.0f}" for r, c in zip(rs, cs)))
    print("(R falls as 1/n, the node C grows by one whole lane per path, so R*C stays about the same: "
          "stacking helps DC drops, not bandwidth)")


#: Dual-fan INA front end (docs/designs/dual-fan-demo): reference divider 10k / 31.6k with 1 uF
#: (tau 7.6 ms), 1 k input filter resistors, INA gain 1 + 2 * 49.9k / 150, readings averaged over
#: 6-8 ms, 14-16 ms and 30-32 ms.
_INA_VCM_FINAL_V = 3.3 * 31.6 / 41.6
_INA_VCM_TAU_S = (10e3 * 31.6e3 / 41.6e3) * 1e-6
_INA_FILTER_R = 1e3
_INA_VREF_V = 0.2519
_INA_GAIN = 1 + 2 * 49.9e3 / 150
_INA_WINDOWS = (("temp_s1", 7e-3, 0.2510), ("temp_s2", 15e-3, 0.7978), ("temp_s4", 31e-3, 1.3437))
_FAST_VCM = ("C1   vcmd gnd 1u", "C1   vcmd gnd 10n")


def ina_offset(run_spice: bool) -> None:
    """Why the dual-fan INA reads 4-5 % high in segment 1 on the module builds (fabric-rules §2 note).

    Two effects add up at the INA output, and only the second differs between boards:

    1. Static, the same on every board: the INA reference pin sits one switch hop (65 Ohm) from
       the lane its buffer regulates, and the difference stage pulls ``(VCM - VREF) / 20k`` through
       that hop: about +7 mV once the common-mode reference has settled at 2.5 V (+4 mV at 6-8 ms).
    2. Settling, module builds only: the two INA inputs (TCF_P, TCF_N) sit behind 1 k filter
       resistors. While the common-mode reference is still charging (tau 7.6 ms; the first reading
       is taken at 6-8 ms), each input lane draws ``C * dV/dt`` through its resistor. On a module
       build one input stays on a local lane and the other crosses modules on a global lane, about
       110-125 pF heavier, so the drops differ by ~16 uV, times the INA gain of 666. It fades with
       the reference. On the flat board the lanes are equal; what is left there (about -4 mV, from
       the thermocouple tap net on the positive side) happens to cancel effect 1 in segment 1.
    """
    from virtual_bench.bench_api import VirtualBench
    from virtual_bench.placer import apply_placement
    import math

    print("\n== Research re-run 6: dual-fan INA offset on the module builds ==")
    dmap = _load("dual_fan")
    for label, prof in (("flat 24", "tessera-24"),) + tuple((lab, p) for lab, p, _ in BUILDS):
        spec = build_board_spec(prof)
        _, sc = _s2(dmap, spec)
        bench = VirtualBench(spec, stack_policy=StackPolicy.from_preset("dc"))
        apply_placement(bench, sc.placement)
        allocs = {a.net_name: a for a in bench.route_all().allocations}
        p, n = allocs["TCF_P"], allocs["TCF_N"]
        dc = n.c_total_pf - p.c_total_pf
        pred = []
        for name, t_mid, level in _INA_WINDOWS:
            dvdt = _INA_VCM_FINAL_V / _INA_VCM_TAU_S * math.exp(-t_mid / _INA_VCM_TAU_S)
            out_v = _INA_GAIN * _INA_FILTER_R * dc * 1e-12 * dvdt
            pred.append(f"{name} {out_v * 1e3:+.1f} mV ({100 * out_v / level:+.1f} %)")
        print(f"{label:11s} TCF_P on {p.resource} ({p.c_total_pf:.0f} pF), TCF_N on {n.resource} ({n.c_total_pf:.0f} pF), "
              f"imbalance {dc:+.0f} pF -> settling term {', '.join(pred)}")
        hop = allocs["VREF_INA"].r_series_ohm / 2
        static = (_INA_VCM_FINAL_V - _INA_VREF_V) / 20e3 * hop
        print(f"{'':11s} reference pin one hop ({hop:.0f} Ohm) from its lane: static term {static * 1e3:+.1f} mV "
              f"once the reference has settled (every board)")
    if not run_spice:
        print("(run with --ina for the ngspice check: as designed, and with the reference settled before the reading)")
        return
    from virtual_bench.subcct_eval import evaluate_partition

    path, _ = DESIGNS["dual_fan"]
    text = path.read_text(encoding="utf-8")
    assert _FAST_VCM[0] in text, "dual-fan deck changed: update _FAST_VCM"
    variants = (("as designed (reference tau 7.6 ms)", text),
                ("reference settled (its 1 uF -> 10 nF)", text.replace(*_FAST_VCM)))
    print("ngspice, first 8 ms only, temp_s1 on the board against the whole design:")
    for vlabel, vtext in variants:
        vmap = map_design(parse_spice_design(path.name, {path.name: vtext}))
        for label, prof in (("flat 24", "tessera-24"),) + tuple((lab, p) for lab, p, _ in BUILDS):
            spec = build_board_spec(prof)
            part, sc = _s2(vmap, spec)
            ev = evaluate_partition(vmap, spec, part, subccts=[sc.index], modes=("matrix",),
                                    analyses=[".tran 100n 8m 0 100n"])
            row = next(r for r in ev["subccts"][0]["rows"] if r["label"] == "temp_s1")
            print(f"  {vlabel:38s} {label:11s} whole {row['whole'] * 1e3:.2f} mV, board {row['matrix'] * 1e3:.2f} mV, "
                  f"delta {row['delta_pct']:+.2f} %")


def _opamp_case(spec: BoardSpec, preset: str) -> dict:
    """``sim_opamp_matrix_parasitics`` with the router's stacking preset (its own router has none)."""
    from virtual_bench import spice_sim

    orig = spice_sim.AutoRouter
    spice_sim.AutoRouter = lambda s: orig(s, stack_policy=StackPolicy.from_preset(preset))  # type: ignore[assignment]
    try:
        r = spice_sim.sim_opamp_matrix_parasitics(spec=spec)
    finally:
        spice_sim.AutoRouter = orig  # type: ignore[assignment]
    c10 = {c["rf_ohm"]: c["matrix"] for c in r["cases"]}[10000]
    return {"sum": r["sourced_parasitics"]["sum_node_c_total_pf"], "out": r["sourced_parasitics"]["out_node_c_total_pf"],
            "peak": c10["peaking_db"], "os": c10["overshoot_pct"]}


def opamp_stacking() -> None:
    """The op-amp check per build with stacking off / dc (signals not stacked) and all (signals x2)."""
    print("\n== Research re-run 5: 10x op-amp overshoot (Rf = 10k) with path stacking ==")
    print("fabric                                   preset   sum_C_pF  out_C_pF  peaking_dB  overshoot_%")
    cases = [("Rev-1 module", build_board_spec("rev1")), ("flat tessera-24", build_board_spec("tessera-24"))]
    cases += [(f"{lab} (local loop, scope on a global lane)", build_board_spec(prof)) for lab, prof, _ in BUILDS]
    for lab, _, lanes in BUILDS:
        x = build_board_spec("rev1")
        # A loop that crosses modules: the whole global lane (trace, connectors and the two other
        # modules' idle taps) in place of the Rev-1 bus trace, as in the ADR-004 section 3 estimate.
        x.abus_trace_c_pf = lanes.trace_c_pf(3) + 2 * 6.0
        x.bridge_trace_c_pf = x.abus_trace_c_pf + 2.0
        cases.append((f"{lab} (loop across modules, est.)", x))
    for label, spec in cases:
        for preset in ("dc", "all"):
            r = _opamp_case(spec, preset)
            name = "off/dc" if preset == "dc" else "all"
            print(f"{label:40s} {name:7s} {r['sum']:9.1f} {r['out']:9.1f} {r['peak']:11.2f} {r['os']:12.1f}")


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
    ap.add_argument("--ina", action="store_true", help="also run the dual-fan INA offset check in ngspice (~6 min)")
    ap.add_argument("--no-spice", action="store_true", help="skip the ngspice op-amp section")
    args = ap.parse_args()
    fabric_scaling()
    hierarchical_counts()
    cross_module_nets()
    lane_count_table()
    stacking_lane_use()
    path_r_c()
    selftest_hardware()
    ina_offset(run_spice=args.ina and not args.no_spice)
    if not args.no_spice:
        opamp_parasitics()
        opamp_stacking()
    if args.fpga:
        fpga_sweep()


if __name__ == "__main__":
    main()
