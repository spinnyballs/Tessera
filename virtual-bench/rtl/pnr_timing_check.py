#!/usr/bin/env python3
"""Phase 0.7 FPGA physical-implementation gate for ``rtl/fpga_crossbar.v``.

Runs the full open-source Lattice iCE40 flow against the Rev-1 package lock and
fails (non-zero exit) unless the design places, routes, and closes timing:

1. ``yosys``         : ``synth_ice40 -device hx`` -> netlist JSON
2. ``nextpnr-ice40`` : ``--hx4k --package tq144 --pcf fpga_crossbar_tq144.pcf``
                       placement + routing at the Rev-1 target clock
3. ``icetime``       : independent static timing analysis of the routed ``.asc``

Usage::

    python rtl/pnr_timing_check.py [--freq-mhz 48] [--seed 1] [--json-out metrics.json]

The tool binaries are resolved from ``PATH`` (``yosys`` / ``nextpnr-ice40`` /
``icetime``), falling back to the YoWASP wheels (``yowasp-yosys`` /
``yowasp-nextpnr-ice40``) for synthesis and place-and-route.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional

RTL_DIR = Path(__file__).resolve().parent
TOP = "fpga_crossbar"
RTL_SRC = RTL_DIR / "fpga_crossbar.v"
PCF = RTL_DIR / "fpga_crossbar_tq144.pcf"

DEVICE = "hx4k"
PACKAGE = "tq144"

# Rev-1 FPGA system clock. 48 MHz is sourced synchronously from the RP2040
# (clk_usb / GPOUT) and leaves >15% margin over the post-route Fmax (~59-61 MHz
# across seeds). See ADR-001 Rev-1.1 amendment.
DEFAULT_TARGET_MHZ = 48.0

# Lattice datasheet capacity of iCE40HX4K (DS1040 Table 1-1). nextpnr exposes the
# full 7,680-LC HX8K die for --hx4k, so the datasheet figure is tracked separately.
HX4K_DATASHEET_LCS = 3520
HX4K_DATASHEET_BRAMS = 20
EXPECTED_USER_IOS = 56


def _which(*names: str) -> Optional[str]:
    for n in names:
        path = shutil.which(n)
        if path:
            return path
    return None


def _run(cmd: List[str], cwd: Path, timeout: int = 900) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout[-4000:]}\nSTDERR:\n{proc.stderr[-4000:]}"
        )
    return proc


def _pcf_pin_count(pcf_path: Path) -> int:
    return sum(1 for line in pcf_path.read_text().splitlines() if line.strip().startswith("set_io "))


def _parse_nextpnr_log(log_text: str) -> Dict[str, object]:
    util: Dict[str, Dict[str, int]] = {}
    for m in re.finditer(r"Info:\s+(\w+):\s+(\d+)/\s*(\d+)\s+\d+%", log_text):
        util[m.group(1)] = {"used": int(m.group(2)), "available": int(m.group(3))}

    fmax_matches = re.findall(
        r"Max frequency for clock\s+'([^']+)':\s+([\d.]+) MHz \((PASS|FAIL) at ([\d.]+) MHz\)",
        log_text,
    )
    clocks = [
        {"clock": name, "fmax_mhz": float(f), "status": status, "target_mhz": float(t)}
        for name, f, status, t in fmax_matches
    ]
    # nextpnr prints the Fmax table after placement and again after routing; keep the final one
    final_clocks: Dict[str, dict] = {}
    for c in clocks:
        final_clocks[c["clock"]] = c

    unrouted = 0
    m_unr = re.findall(r"(\d+)\s+unrouted", log_text)
    if m_unr:
        unrouted = int(m_unr[-1])

    return {"utilisation": util, "clocks": list(final_clocks.values()), "unrouted_nets": unrouted}


def _parse_icetime(text: str) -> Dict[str, object]:
    delay = re.search(r"Total path delay:\s+([\d.]+) ns \(([\d.]+) MHz\)", text)
    check = re.search(r"Checking ([\d.]+) ns \(([\d.]+) MHz\) clock constraint: (PASSED|FAILED)", text)
    return {
        "critical_path_ns": float(delay.group(1)) if delay else None,
        "fmax_mhz": float(delay.group(2)) if delay else None,
        "constraint_period_ns": float(check.group(1)) if check else None,
        "constraint_passed": bool(check and check.group(3) == "PASSED"),
    }


def run_flow(freq_mhz: float = DEFAULT_TARGET_MHZ, seed: int = 1, workdir: Optional[Path] = None) -> Dict[str, object]:
    """Run synth -> place & route -> STA and return a metrics dictionary.

    Raises ``RuntimeError`` if any tool is missing or any step fails.
    """
    yosys = _which("yosys", "yowasp-yosys")
    nextpnr = _which("nextpnr-ice40", "yowasp-nextpnr-ice40")
    icetime = _which("icetime")
    missing = [n for n, p in (("yosys", yosys), ("nextpnr-ice40", nextpnr), ("icetime", icetime)) if p is None]
    if missing:
        raise RuntimeError(f"Missing FPGA toolchain binaries on PATH: {missing}")

    own_tmp = None
    if workdir is None:
        own_tmp = tempfile.TemporaryDirectory(prefix="tessera_pnr_")
        workdir = Path(own_tmp.name)
    try:
        netlist = workdir / f"{TOP}.json"
        asc = workdir / f"{TOP}.asc"
        pnr_log = workdir / "nextpnr.log"

        # Output files are passed relative to ``workdir`` (YoWASP's WASI sandbox
        # only maps the working directory for writes).
        # 1. Synthesis. `$scopeinfo` cells (yosys >= 0.38) carry no logic and are
        #    removed so older nextpnr releases accept the netlist.
        _run(
            [
                yosys,
                "-q",
                "-p",
                (
                    f"read_verilog {RTL_SRC.as_posix()}; "
                    f"synth_ice40 -top {TOP} -device hx -noabc9; "
                    "select -clear; delete t:$scopeinfo; "
                    f"write_json {netlist.name}"
                ),
            ],
            cwd=workdir,
        )

        # 2. Place & route at the target clock (fails on timing violation or unroutable nets)
        _run(
            [
                nextpnr,
                f"--{DEVICE}",
                "--package",
                PACKAGE,
                "--pcf",
                PCF.as_posix(),
                "--json",
                netlist.name,
                "--asc",
                asc.name,
                "--freq",
                f"{freq_mhz:g}",
                "--seed",
                str(seed),
                "-l",
                pnr_log.name,
                "-q",
            ],
            cwd=workdir,
        )
        pnr = _parse_nextpnr_log(pnr_log.read_text())

        # 3. Independent static timing with icetime on the routed bitstream
        sta = _run(
            [
                icetime,
                "-d",
                DEVICE,
                "-P",
                PACKAGE,
                "-p",
                PCF.as_posix(),
                "-c",
                f"{freq_mhz:g}",
                "-t",
                asc.name,
            ],
            cwd=workdir,
        )
        icet = _parse_icetime(sta.stdout + sta.stderr)
    finally:
        if own_tmp is not None:
            own_tmp.cleanup()

    util = pnr["utilisation"]  # type: ignore[index]
    lcs = util.get("ICESTORM_LC", {}).get("used", 0)  # type: ignore[union-attr]
    period_ns = 1000.0 / freq_mhz
    crit_ns = icet["critical_path_ns"]
    metrics: Dict[str, object] = {
        "device": f"iCE40{DEVICE.upper()}-{PACKAGE.upper()}",
        "target_mhz": freq_mhz,
        "seed": seed,
        "pcf_pins": _pcf_pin_count(PCF),
        "nextpnr": pnr,
        "icetime": icet,
        "slack_ns": round(period_ns - crit_ns, 3) if isinstance(crit_ns, float) else None,
        "lc_used": lcs,
        "lc_pct_of_hx4k_datasheet": round(100.0 * lcs / HX4K_DATASHEET_LCS, 1),
    }
    return metrics


def check_metrics(metrics: Dict[str, object]) -> List[str]:
    """Return a list of gate failures (empty list == PASS)."""
    failures: List[str] = []
    if metrics["pcf_pins"] != EXPECTED_USER_IOS:
        failures.append(f"PCF constrains {metrics['pcf_pins']} IOs (expected {EXPECTED_USER_IOS}).")
    pnr = metrics["nextpnr"]
    util = pnr["utilisation"]  # type: ignore[index]
    sb_io = util.get("SB_IO", {}).get("used")  # type: ignore[union-attr]
    if sb_io != EXPECTED_USER_IOS:
        failures.append(f"Placed {sb_io} SB_IO (expected {EXPECTED_USER_IOS}).")
    brams = util.get("ICESTORM_RAM", {}).get("used", 0)  # type: ignore[union-attr]
    if brams > HX4K_DATASHEET_BRAMS:
        failures.append(f"{brams} BRAMs exceed iCE40HX4K's {HX4K_DATASHEET_BRAMS}.")
    if pnr["unrouted_nets"]:  # type: ignore[index]
        failures.append(f"{pnr['unrouted_nets']} unrouted nets.")  # type: ignore[index]
    clocks = pnr["clocks"]  # type: ignore[index]
    if not clocks:
        failures.append("nextpnr reported no clock Fmax.")
    for c in clocks:  # type: ignore[union-attr]
        if c["status"] != "PASS":
            failures.append(f"nextpnr: {c['clock']} Fmax {c['fmax_mhz']} MHz < {c['target_mhz']} MHz.")
    icet = metrics["icetime"]
    if not icet["constraint_passed"]:  # type: ignore[index]
        failures.append(f"icetime: critical path {icet['critical_path_ns']} ns fails {metrics['target_mhz']} MHz.")  # type: ignore[index]
    slack = metrics["slack_ns"]
    if slack is None or slack <= 0.0:
        failures.append(f"Non-positive icetime slack ({slack} ns).")
    return failures


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--freq-mhz", type=float, default=DEFAULT_TARGET_MHZ)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args(argv)

    metrics = run_flow(args.freq_mhz, args.seed)
    failures = check_metrics(metrics)
    metrics["passed"] = not failures
    metrics["failures"] = failures

    text = json.dumps(metrics, indent=2)
    print(text)
    if args.json_out:
        args.json_out.write_text(text + "\n")

    if failures:
        print("\nFPGA PnR/timing gate FAILED:", file=sys.stderr)
        for f in failures:
            print(f"  - {f}", file=sys.stderr)
        return 1
    clk = metrics["nextpnr"]["clocks"][0]  # type: ignore[index]
    print(
        f"\nFPGA PnR/timing gate PASSED: {metrics['device']} @ {args.freq_mhz:g} MHz, "
        f"nextpnr Fmax {clk['fmax_mhz']} MHz, icetime slack {metrics['slack_ns']} ns, "
        f"{metrics['lc_used']} LCs."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
