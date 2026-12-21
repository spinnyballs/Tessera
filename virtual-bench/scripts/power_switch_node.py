"""What open power-bay switches do to a buck's switch node (docs/hardware/power-relay-study.md).

    python scripts/power_switch_node.py      # needs ngspice on PATH, about a minute

A 24 V to 5 V, 500 kHz buck runs at a fixed duty into 1.67 ohm (about 3.3 A). Its switch node reaches the
inductor through the power matrix: one closed switch (the partner link) or two (through a bus). Every other
crosspoint on that copper is open. An open relay is about 1 pF; an open MOSFET crosspoint is a back-to-back
common-source pair whose output capacitance is charged and discharged every cycle, and whose gate is only
held off by the driver's hold resistance.

The buck is a stand-in (ideal-ish high-side switch, Schottky, no controller) and the MOSFETs are ngspice VDMOS
models fitted to a few datasheet numbers, so compare the rows with each other; don't read them as efficiency.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

# Open crosspoints hanging on the switch node. Trimmed matrix (F): P2 keeps 4 open bus switches and the partner's
# P1 keeps 5; the partner link is closed. Today's matrix: P2, P1 and the bus between them, through 2 closed switches.
TRIMMED, TODAY = 9, 36
RLOAD = 1.667


@dataclass(frozen=True)
class Fet:
    """One half of a dual MOSFET, worst-case threshold, from its datasheet (typical unless noted)."""

    name: str
    vth_min: float
    rd_mohm: float  # drain + body share of RDS(on)
    rs_mohm: float
    cgs_pf: float
    crss_pf: float
    cjo_pf: float  # zero-bias drain-source capacitance
    pair_mohm: float  # closed crosspoint: both halves in series, 10 V gate


# A 1.0 V minimum threshold and 15 pF of Crss: the kind of part to avoid here.
LOW_VTH = "DMT6018LDR (1.0 V threshold)"

# Two capacitance fits per TI part: "Coss" matches Coss at 30 V, "Qoss" matches the output charge at 30 V.
FETS = {
    "CSD88537ND, Coss fit": Fet("CSD88537ND", 2.6, 4, 2, 1076, 4.0, 800, 25),
    "CSD88537ND, Qoss fit": Fet("CSD88537ND", 2.6, 4, 2, 1400, 5.2, 3000, 25),
    "CSD88539ND, Coss fit": Fet("CSD88539ND", 2.6, 8, 5, 568, 2.0, 421, 46),
    "CSD88539ND, Qoss fit": Fet("CSD88539ND", 2.6, 8, 5, 568, 2.0, 1150, 46),
    LOW_VTH: Fet("DMT6018LDR", 1.0, 8, 5, 854, 15, 1330, 26),
}


@dataclass(frozen=True)
class Case:
    fet: str
    n_open: int
    far: str = "1"  # what the other side of each open switch sits on, ohm to ground (100 pF across it)
    hold: str = "1Meg"  # gate hold-off resistance


def deck(case: Case) -> str:
    fet = FETS[case.fet]
    via_bus = case.n_open == TODAY or case.n_open == -TODAY
    lines = [
        "* open power crosspoints on a buck switch node",
        f".model QSW VDMOS(NCHAN Vto={fet.vth_min} Kp=60 Rd={fet.rd_mohm}m Rs={fet.rs_mohm}m Rg=2 Cgs={fet.cgs_pf}p "
        f"Cgdmax=600p Cgdmin={fet.crss_pf}p a=0.5 Cjo={fet.cjo_pf}p M=0.5 VJ=0.8 Is=1p Rb=8m ksubthres=0.1)",
        ".subckt XOPEN a b RG=1Meg", "M1 a g s QSW", "M2 b g s QSW", "Rg g s {RG}", "Cg g s 1p", ".ends",
        ".model DFW D(IS=5u RS=25m N=1.05 CJO=200p M=0.5 BV=40 IBV=1m)",
        ".model SWHS SW(VT=0.5 VH=0.2 RON=0.11 ROFF=10Meg)",
        "VIN vin 0 24",
        "VG gate 0 PULSE(0 1 0 20n 20n 0.483u 2u)",
        "S1 vin ph gate 0 SWHS",
        "D1 0 ph DFW",
    ]
    if via_bus:
        lines += [f"RC1 ph bus {fet.pair_mohm}m", f"RC2 bus lx0 {fet.pair_mohm}m"]
    else:
        lines += [f"RC1 ph lx0 {fet.pair_mohm}m"]
    for i in range(max(case.n_open, 0)):
        node = "ph" if i < 5 or not via_bus else "lx0" if i < 10 else "bus"
        lines += [f"XO{i} {node} far{i} XOPEN RG={case.hold}", f"RF{i} far{i} 0 {case.far}", f"CF{i} far{i} 0 100p"]
    lines += [
        "L1 lx0 lx 10u IC=3", "RL1 lx vout 25m",
        "CO1 vout c1 47u IC=5", "RCO1 c1 0 80m", "CO2 vout c2 10u IC=5", "RCO2 c2 0 5m",
        f"RLOAD vout 0 {RLOAD}",
        ".options method=gear reltol=1e-3",
        ".tran 2n 460u 400u 2n uic",
        ".meas tran vout AVG v(vout) FROM=400u TO=460u",
        ".meas tran pin AVG par('-24*i(vin)') FROM=400u TO=460u",
        f".meas tran pout AVG par('v(vout)*v(vout)/{RLOAD}') FROM=400u TO=460u",
    ]
    if case.n_open > 0:
        lines.append(".meas tran vgs MAX par('v(xo0.g)-v(xo0.s)') FROM=400u TO=460u")
    return "\n".join(lines + [".end", ""])


def run(case: Case, workdir: Path, index: int) -> Dict[str, float]:
    path = workdir / f"case{index}.cir"
    path.write_text(deck(case))
    out = subprocess.run(["ngspice", "-b", str(path)], capture_output=True, text=True, timeout=300, cwd=workdir)
    text = out.stdout + out.stderr
    meas = {k: float(v) for k, v in re.findall(r"^(\w+)\s+=\s+([-+0-9.eE]+)", text, re.M)}
    if not {"vout", "pin", "pout"} <= set(meas):
        sys.exit(f"ngspice gave no measurements for {case}:\n{text[-800:]}")
    return meas


def main() -> None:
    if not shutil.which("ngspice"):
        sys.exit("ngspice is not on PATH")
    baselines = [Case(f, n) for f in ("CSD88537ND, Coss fit", "CSD88539ND, Coss fit", LOW_VTH) for n in (0, -TODAY)]
    cases: List[Case] = [Case(f, n) for f in FETS for n in (TRIMMED, TODAY)]
    cases += [Case(f, TRIMMED, far="10k", hold=h)
              for f in ("CSD88537ND, Coss fit", "CSD88539ND, Coss fit") for h in ("1Meg", "100k")]
    cases += [Case(LOW_VTH, TRIMMED, far="10k", hold=h) for h in ("1Meg", "100k")]
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(4) as pool:
        everything = baselines + cases
        results = list(pool.map(lambda ic: run(ic[1], Path(tmp), ic[0]), enumerate(everything)))
    loss = {c: r["pin"] - r["pout"] for c, r in zip(everything, results)}

    print("## Path only: every other switch absent\n")
    print("| Closed path | Vout (V) | Total loss (W) |\n| :-- | ---: | ---: |")
    for case, r in zip(baselines, results):
        fet = FETS[case.fet]
        how = "two switches through a bus" if case.n_open else "one partner-link switch"
        print(f"| {fet.name}, {how} | {r['vout']:.2f} | {loss[case]:.2f} |")
    print("\n## With the open switches\n")
    print("| Switch | Matrix | Far side | Gate hold | Extra loss (W) | Highest gate voltage on an open pair (V) |")
    print("| :-- | :-- | ---: | ---: | ---: | ---: |")
    for case, r in list(zip(everything, results))[len(baselines):]:
        path = case.fet.replace("Qoss", "Coss")  # the closed path has no capacitance, so one baseline serves both fits
        base = Case(path, -TODAY if case.n_open == TODAY else 0)
        name = "today, 36 open" if case.n_open == TODAY else "trimmed, 9 open"
        print(f"| {case.fet} | {name} | {case.far} ohm | {case.hold} | {loss[case] - loss[base]:.2f} | {r['vgs']:.2f} |")


if __name__ == "__main__":
    main()
