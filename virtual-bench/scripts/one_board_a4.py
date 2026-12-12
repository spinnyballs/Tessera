"""One-board 24-bay build (ADR-004 option A'): A4 floorplan, global-lane parasitics, power, flatness.

Option A' puts the hierarchical fabric of ADR-004 (three Rev-1 local crossbars plus a few global lanes) on one
A4 PCB instead of three modules on a backplane. This script works out what is specific to that build:

1. the A4 floorplan (three Rev-1 module regions side by side, support strip below),
2. global-lane length and capacitance on one board vs. through a backplane, and what that does to the
   matrix-routed 10x op-amp (``sim_opamp_matrix_parasitics``, needs ngspice),
3. IR drop on the shared 5 A power relay buses (copper pour vs. backplane connector pins),
4. board flatness under tile insertion force (standoff spacing for the gantry's +/-0.2 mm budget).

Usage (from ``virtual-bench/``)::

    python scripts/one_board_a4.py              # all sections
    python scripts/one_board_a4.py --no-spice   # skip ngspice
    python scripts/one_board_a4.py --png out.png  # also draw the floorplan (needs matplotlib)

Every number is an estimate from the stated assumptions (the ASSUMPTIONS block below). Change them there.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from virtual_bench.spec import (  # noqa: E402
    _MODULE_ANA_LAYOUT,
    _MODULE_DIG_LAYOUT,
    _MODULE_PWR_LAYOUT,
    build_board_spec,
)

# ---------------------------------------------------------------------------
# ASSUMPTIONS (estimates; replace with P1.1 / P1.3 numbers when they exist)
# ---------------------------------------------------------------------------
A4_W_MM, A4_H_MM = 297.0, 210.0
EDGE_MM = 6.0                      # board-edge keep-out (rails, V-score, fixture clamps)
SIGNAL_BAY_MM = (22.0, 30.0)       # signal bay pocket incl. bezel (fits Rev-1's 25 x 35 mm bay pitch)
POWER_BAY_MM = (30.0, 30.0)        # power bay pocket (Rev-1 power bays sit 35 mm apart)
BAY_ROW_TOP_MM = 6.0               # board y of the module frame origin (Rev-1 D row centre is at +20 mm)
TRACE_C_PF_PER_MM = 0.12           # inner-layer lane on 4-layer FR4, ~55-60 ohm (0.10-0.14 typical)
TAP_C_OSS_PF = 4.0                 # extra inactive-switch C per module the lane taps (ADR-004 estimate)
# Backplane reference (ADR-004 §3 estimate): 3 module stubs of 8 pF + ~16 pF backplane + ~3 pF connector.
BACKPLANE_STUB_PF, BACKPLANE_RUN_PF, BACKPLANE_CONN_PF = 8.0, 16.0, 3.0
MODULE_PITCH_BACKPLANE_MM = 120.0
# Power relay buses: 2 oz outer copper (70 um), pour width, connector pin data for the backplane case.
CU_RHO_OHM_M = 1.72e-8
CU_T_M = 70e-6
POUR_W_MM = 6.0
CONN_PIN_A, CONN_PIN_MOHM = 3.0, 10.0   # 2.54 mm gold box header, per contact (derated)
BUS_A = 5.0
# Flatness: FR4 flexural modulus, tile insertion / magnet force, gantry budget.
FR4_E_N_MM2 = 22_000.0
INSERT_FORCE_N = 6.0                # ~600 gf bay magnet pull plus seating force
FLATNESS_BUDGET_MM = 0.05           # share of the +/-0.2 mm repeatability budget allowed for board sag


@dataclass
class Rect:
    name: str
    x: float
    y: float
    w: float
    h: float
    kind: str

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


def module_span_x() -> Tuple[float, float]:
    """Min/max x of the bay pockets inside one Rev-1 module frame."""
    xs = [(x - SIGNAL_BAY_MM[0] / 2, x + SIGNAL_BAY_MM[0] / 2) for x, *_ in _MODULE_DIG_LAYOUT + _MODULE_ANA_LAYOUT]
    xs += [(x - POWER_BAY_MM[0] / 2, x + POWER_BAY_MM[0] / 2) for x, *_ in _MODULE_PWR_LAYOUT]
    return min(a for a, _ in xs), max(b for _, b in xs)


def a4_floorplan(pitch_mm: float | None = None) -> Dict[str, object]:
    """Lay three Rev-1 module frames side by side on A4 landscape, centred, with a support strip below."""
    lo, hi = module_span_x()
    span = hi - lo
    usable = A4_W_MM - 2 * EDGE_MM
    # widest pitch that still fits: leave the remaining width as gaps between module regions
    max_pitch = (usable - span) / 2
    pitch = min(pitch_mm or max_pitch, max_pitch)
    x0 = (A4_W_MM - (2 * pitch + span)) / 2 - lo
    bays: List[Rect] = []
    n = 0
    for m in range(3):
        ox = x0 + m * pitch
        for prefix, layout, size, kind in (
            ("D", _MODULE_DIG_LAYOUT, SIGNAL_BAY_MM, "digital"),
            ("A", _MODULE_ANA_LAYOUT, SIGNAL_BAY_MM, "analog"),
            ("P", _MODULE_PWR_LAYOUT, POWER_BAY_MM, "power"),
        ):
            for i, (x, y, *_r) in enumerate(layout):
                bid = f"{prefix}{m * len(layout) + i}"
                bays.append(Rect(bid, ox + x - size[0] / 2, BAY_ROW_TOP_MM + y - size[1] / 2, size[0], size[1], kind))
                n += 1
    bay_bottom = max(b.y + b.h for b in bays)
    strip_top = bay_bottom + 8.0
    strip_h = A4_H_MM - EDGE_MM - strip_top
    regions = []
    dig_y = BAY_ROW_TOP_MM + min(y for _, y, *_r in _MODULE_DIG_LAYOUT) - SIGNAL_BAY_MM[1] / 2
    ana_y = BAY_ROW_TOP_MM + max(y for _, y, *_r in _MODULE_ANA_LAYOUT) + SIGNAL_BAY_MM[1] / 2
    for m in range(3):
        ox = x0 + m * pitch
        # Bottom side, under the D and A rows: FPGA under D, ~10 CH446Q + ~5 ADG1414 + RC banks under A.
        regions.append(Rect(f"module {m} fabric\n(bottom side)", ox + lo, dig_y, span, ana_y - dig_y, "fabric"))
        regions.append(Rect(f"module {m}: RP2040,\nINA219 I2C, analog rails", ox + lo, strip_top, span, strip_h * 0.45, "module"))
    centre = x0 + pitch + (lo + hi) / 2
    low = strip_top + strip_h * 0.52
    regions.append(Rect("USB hub + E-stop\n+ watchdog", centre - 30, low, 60, strip_h * 0.48, "support"))
    regions.append(Rect("instrument taps\n(SMA, centre)", centre - 30 - 75, low, 70, strip_h * 0.48, "instr"))
    regions.append(Rect("24 V entry, eFuses,\nrelay drivers", centre + 35, low, 70, strip_h * 0.48, "power"))
    # Global spine: between the analog row and the power row, from module 0's first analog tap to module 2's last.
    ana = [b for b in bays if b.kind == "analog"]
    spine_y = (max(b.y + b.h for b in ana) + min(b.y for b in bays if b.kind == "power")) / 2
    spine = (min(b.cx for b in ana), max(b.cx for b in ana), spine_y)
    dig = [b for b in bays if b.kind == "digital"]
    od_spine = (min(b.cx for b in dig), max(b.cx for b in dig), max(b.y + b.h for b in dig) + 2.5)
    pwr = [b for b in bays if b.kind == "power"]
    pwr_bus = (min(b.cx for b in pwr), max(b.cx for b in pwr))
    return {
        "pitch": pitch, "x0": x0, "span": span, "bays": bays, "regions": regions, "spine": spine,
        "od_spine": od_spine, "power_bus": pwr_bus, "strip_top": strip_top, "bay_bottom": bay_bottom,
    }


def report_floorplan(fp: Dict[str, object]) -> None:
    bays: List[Rect] = fp["bays"]  # type: ignore[assignment]
    print("== A4 floorplan (three Rev-1 module frames side by side) ==")
    print(f"board {A4_W_MM:.0f} x {A4_H_MM:.0f} mm, edge keep-out {EDGE_MM:.0f} mm, {len(bays)} bays")
    print(f"module bay span {fp['span']:.0f} mm, module pitch {fp['pitch']:.1f} mm "
          f"(backplane build: ~{MODULE_PITCH_BACKPLANE_MM:.0f} mm)")
    print(f"bay area y {BAY_ROW_TOP_MM:.0f}-{fp['bay_bottom']:.0f} mm; support strip y {fp['strip_top']:.0f}-"
          f"{A4_H_MM - EDGE_MM:.0f} mm ({A4_H_MM - EDGE_MM - fp['strip_top']:.0f} mm tall)")
    xs = sorted({round(b.cx, 1) for b in bays if b.kind == "analog"})
    print("analog bay centres x:", ", ".join(f"{x:.1f}" for x in xs))
    gaps = [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]
    print(f"gap between module regions (edge to edge): {fp['pitch'] - fp['span']:.1f} mm; widest analog step {max(gaps):.1f} mm")


def lane_parasitics(fp: Dict[str, object]) -> Dict[str, float]:
    x_lo, x_hi, _ = fp["spine"]  # type: ignore[misc]
    spine_mm = x_hi - x_lo
    onboard = spine_mm * TRACE_C_PF_PER_MM + 3 * TAP_C_OSS_PF
    backplane = 3 * (BACKPLANE_STUB_PF + TAP_C_OSS_PF) + BACKPLANE_RUN_PF + BACKPLANE_CONN_PF
    # Instruments in the centre of the spine: worst-case instrument-to-tap distance.
    centre = (x_lo + x_hi) / 2
    print("\n== Global lane (GBUS / HV_GBUS) on one board vs. backplane ==")
    print(f"analog spine length {spine_mm:.0f} mm (passes every analog bay; no stubs or connector)")
    print(f"on-board lane trace term: {spine_mm:.0f} mm x {TRACE_C_PF_PER_MM} pF/mm + 3 x {TAP_C_OSS_PF:.0f} pF taps = {onboard:.1f} pF")
    print(f"backplane lane trace term (ADR-004 §3): 3 x ({BACKPLANE_STUB_PF:.0f}+{TAP_C_OSS_PF:.0f}) + "
          f"{BACKPLANE_RUN_PF:.0f} + {BACKPLANE_CONN_PF:.0f} = {backplane:.1f} pF")
    for cpm in (0.08, 0.10, 0.12, 0.14):
        print(f"  sweep {cpm:.2f} pF/mm -> on-board {spine_mm * cpm + 3 * TAP_C_OSS_PF:.1f} pF")
    print(f"instrument taps at the spine centre: worst tap {max(centre - x_lo, x_hi - centre):.0f} mm away")
    od_lo, od_hi, _ = fp["od_spine"]  # type: ignore[misc]
    print(f"OD global lanes along the digital row: {od_hi - od_lo:.0f} mm, ~{(od_hi - od_lo) * TRACE_C_PF_PER_MM:.0f} pF "
          f"(I2C at 400 kHz tolerates 400 pF)")
    return {"spine_mm": spine_mm, "onboard_pf": onboard, "backplane_pf": backplane}


def opamp_sim(onboard_pf: float, backplane_pf: float) -> None:
    from virtual_bench.spice_sim import sim_opamp_matrix_parasitics

    print("\n== 10x op-amp with a matrix-routed loop (sim_opamp_matrix_parasitics, Rf = 10k) ==")
    cases = [("Rev-1 module (local net)", None)]
    cases += [("cross-module, backplane (ADR-004 est.)", backplane_pf), ("cross-module, one A4 board", onboard_pf)]
    for label, trace in cases:
        spec = build_board_spec("rev1")
        if trace is not None:
            spec.abus_trace_c_pf = trace
            spec.bridge_trace_c_pf = trace + 2.0
        r = sim_opamp_matrix_parasitics(spec=spec)
        sp = r["sourced_parasitics"]
        c10 = {c["rf_ohm"]: c["matrix"] for c in r["cases"]}[10000]
        print(f"{label}: trace term {spec.abus_trace_c_pf:.1f} pF, sum node {sp['sum_node_c_total_pf']} pF, "
              f"peaking {c10['peaking_db']} dB, overshoot {c10['overshoot_pct']} %")


def power_buses(fp: Dict[str, object]) -> None:
    lo, hi = fp["power_bus"]  # type: ignore[misc]
    length_m = (hi - lo) / 1000.0
    r_pour = CU_RHO_OHM_M * length_m / (POUR_W_MM / 1000.0 * CU_T_M)
    pins = -(-BUS_A // CONN_PIN_A)  # ceil
    r_conn = CONN_PIN_MOHM / 1000.0 / pins
    # backplane worst case: run plus two connector crossings (out of module 0, into module 2)
    r_back = CU_RHO_OHM_M * (2 * MODULE_PITCH_BACKPLANE_MM / 1000.0) / (POUR_W_MM / 1000.0 * CU_T_M) + 2 * r_conn
    print("\n== Shared 5 A power relay buses (6 buses: VIN/VOUT/PGND/LOAD/AUX0-1) ==")
    print(f"one board: {length_m * 1000:.0f} mm of {POUR_W_MM:.0f} mm 2 oz pour -> {r_pour * 1000:.1f} mOhm, "
          f"{r_pour * BUS_A * 1000:.0f} mV / {r_pour * BUS_A ** 2:.2f} W at {BUS_A:.0f} A")
    print(f"backplane: {int(pins)} pins per bus per crossing -> {6 * int(pins)} power pins per connector; worst path "
          f"{r_back * 1000:.1f} mOhm, {r_back * BUS_A * 1000:.0f} mV at {BUS_A:.0f} A")


def flatness() -> None:
    print("\n== Board sag under tile insertion (point load, simply supported strip, 1 bay wide) ==")
    width = SIGNAL_BAY_MM[0]
    for t in (1.6, 2.0, 2.4):
        inertia = width * t ** 3 / 12.0
        ok = []
        for span in (40, 60, 80, 100, 120):
            sag = INSERT_FORCE_N * span ** 3 / (48 * FR4_E_N_MM2 * inertia)
            ok.append(f"{span} mm: {sag:.3f}")
        # largest span inside the budget
        smax = (FLATNESS_BUDGET_MM * 48 * FR4_E_N_MM2 * inertia / INSERT_FORCE_N) ** (1 / 3)
        print(f"{t} mm FR4: " + ", ".join(ok) + f" mm sag -> standoffs every <= {smax:.0f} mm for {FLATNESS_BUDGET_MM} mm")


def draw(fp: Dict[str, object], path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.patches as mp
    import matplotlib.pyplot as plt

    colors = {"digital": "#4c8bf5", "analog": "#8b5cf6", "power": "#f59e0b", "fabric": "#6b7280",
              "support": "#34d399", "instr": "#e040fb", "module": "#9ca3af"}
    fig, ax = plt.subplots(figsize=(11.7, 8.3), dpi=110)
    ax.add_patch(mp.Rectangle((0, 0), A4_W_MM, A4_H_MM, fill=False, lw=2))
    ax.add_patch(mp.Rectangle((EDGE_MM, EDGE_MM), A4_W_MM - 2 * EDGE_MM, A4_H_MM - 2 * EDGE_MM, fill=False, ls=":", lw=0.8))
    for r in fp["regions"] + fp["bays"]:  # type: ignore[operator]
        if r.kind == "fabric":  # bottom-side outline, drawn under the bays
            ax.add_patch(mp.Rectangle((r.x - 1.5, r.y - 1.5), r.w + 3, r.h + 3, fill=False, ls="-.", lw=1, ec=colors[r.kind]))
            continue
        ax.add_patch(mp.Rectangle((r.x, r.y), r.w, r.h, fc=colors[r.kind], alpha=0.35, ec=colors[r.kind]))
        ax.text(r.cx, r.cy, r.name, ha="center", va="center", fontsize=7)
    for m in range(3):
        ox = fp["x0"] + m * fp["pitch"]  # type: ignore[operator]
        lo, hi = module_span_x()
        ax.add_patch(mp.Rectangle((ox + lo - 3, 2), hi - lo + 6, fp["bay_bottom"] - 0.5, fill=False, ls="--", lw=0.8, ec="#555"))  # type: ignore[operator]
        ax.text(ox + (lo + hi) / 2, 3.5, f"module region {m}", ha="center", fontsize=8, color="#555")
    x_lo, x_hi, y = fp["spine"]  # type: ignore[misc]
    ax.plot([x_lo, x_hi], [y, y], color="#8b5cf6", lw=3)
    ax.text(x_lo, y - 0.8, "8 GBUS + 2 HV_GBUS", va="bottom", fontsize=6)
    x_lo, x_hi, y = fp["od_spine"]  # type: ignore[misc]
    ax.plot([x_lo, x_hi], [y, y], color="#4c8bf5", lw=2)
    ax.text(x_lo, y - 0.8, "2 OD lanes", va="bottom", fontsize=6)
    lo, hi = fp["power_bus"]  # type: ignore[misc]
    py = max(b.y + b.h for b in fp["bays"]) + 3  # type: ignore[union-attr]
    ax.plot([lo, hi], [py, py], color="#f59e0b", lw=5)
    ax.text(lo, py + 3.2, "6 power relay buses (5 A, 2 oz pour)", va="top", fontsize=6)
    ax.set_xlim(-5, A4_W_MM + 5)
    ax.set_ylim(A4_H_MM + 5, -5)
    ax.set_aspect("equal")
    ax.set_title(f"Tessera 24-bay on one A4 board (option A'): module pitch {fp['pitch']:.0f} mm, top side")
    ax.set_xlabel("mm    (dash-dot outline: module fabric on the bottom side, FPGA under the D row, "
                  "CH446Q / ADG1414 / RC banks under the A row)")
    fig.tight_layout()
    fig.savefig(path)
    print(f"\nfloorplan written to {path}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-spice", action="store_true", help="skip the ngspice op-amp section")
    ap.add_argument("--pitch", type=float, default=95.0, help="module pitch in mm (default 95; capped at the widest that fits A4)")
    ap.add_argument("--png", type=Path, default=None, help="draw the floorplan to this PNG")
    args = ap.parse_args()
    fp = a4_floorplan(args.pitch)
    report_floorplan(fp)
    lanes = lane_parasitics(fp)
    if not args.no_spice:
        opamp_sim(lanes["onboard_pf"], lanes["backplane_pf"])
    power_buses(fp)
    flatness()
    if args.png:
        draw(fp, args.png)


if __name__ == "__main__":
    main()
