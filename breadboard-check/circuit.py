"""Read a small circuit file and predict each node's DC voltage, with a band, using ngspice.

A circuit file is a plain SPICE netlist. Lines starting with ``*@`` are comments to SPICE and
instructions to this script; README.md lists them.
"""
from __future__ import annotations

import glob
import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Set, Tuple

from readings import Meter, Reading

_SUFFIX = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15, "": 1.0}
_NUMBER = re.compile(r"([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(meg|[tgkmunpf]?)[a-z]*", re.I)
_HOLE = re.compile(r"\d+[LR]")
_KEEP = (".model", ".param", ".func", ".subckt", ".ends")
_DROP = (".end", ".op", ".tran", ".ac", ".dc", ".print", ".plot", ".probe", ".save", ".meas", ".measure", ".title", ".options", ".option")
_PINS = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "D": 2, "B": 2, "E": 2, "G": 2, "F": 2, "H": 2, "Q": 3, "J": 3, "M": 4}
_PER_RUN = 150  # circuits solved side by side in one ngspice run


class CircuitError(Exception):
    """Something the person can fix: the circuit file, or ngspice itself."""


def number(text: str) -> float:
    m = _NUMBER.fullmatch(text.strip())
    if not m:
        raise CircuitError(f"'{text}' is not a number")
    return float(m[1]) * _SUFFIX[m[2].lower()]


def ohms(value: float) -> str:
    for size, letter in ((1e6, "M"), (1e3, "k")):
        if value >= size:
            return f"{value / size:g}{letter}"
    return f"{value:g}"


@dataclass
class Circuit:
    title: str = ""
    lines: List[List[str]] = field(default_factory=list)          # netlist lines, split into words
    supply: Optional[str] = None
    reads: List[Tuple[str, str, str]] = field(default_factory=list)     # node, hole, what it is
    spreads: Dict[str, Tuple[float, float, str]] = field(default_factory=dict)  # low, high, what it is
    tolerances: Dict[str, float] = field(default_factory=dict)          # percent, over the general one
    fixed: Set[str] = field(default_factory=set)
    places: Dict[str, List[str]] = field(default_factory=dict)
    chips: Dict[str, Tuple[str, List[Tuple[str, str]]]] = field(default_factory=dict)
    wires: List[Tuple[str, str]] = field(default_factory=list)

    @property
    def parts(self) -> Dict[str, List[str]]:
        return {w[0]: w for w in self.lines if not w[0].startswith(".")}

    def nodes_of(self, part: str) -> List[str]:
        words = self.parts[part]
        n = _PINS.get(part[0].upper(), len(words) - 2)
        return [w.lower() for w in words[1:1 + n]]

    def value(self, part: str) -> float:
        return number(self.parts[part][-1])

    def resistors(self) -> List[str]:
        """The real resistors, in file order."""
        return [p for p in self.parts if p[0].upper() == "R" and p not in self.fixed]

    def suspects(self) -> List[str]:
        """Every real part a person could name as the faulty one."""
        return [p for p in self.parts if p[0].upper() in "RDQ" and p not in self.fixed] + list(self.chips)

    def rows(self) -> Set[Tuple[int, str]]:
        holes = [h for hs in self.places.values() for h in hs] + [h for w in self.wires for h in w]
        holes += [h for _, pins in self.chips.values() for _, h in pins]
        return {(int(h[:-1]), h[-1]) for h in holes if h not in "+-"}

    def body(self, changes: Mapping[str, object]) -> List[str]:
        """The netlist with some values replaced, one leg pulled out or one part turned round."""
        left = dict(changes)
        opened, flipped = left.pop("open", None), left.pop("flip", None)
        out = []
        for words in self.lines:
            w = list(words)
            if w[0] in left:
                w[-1] = f"{left.pop(w[0]):.9g}"
            elif w[0].lower() == ".model":
                line = " ".join(w)
                for key in [k for k in left if k.startswith(f"{w[1]}(")]:
                    name = re.escape(key[len(w[1]) + 1:-1])
                    line = re.sub(rf"\b{name}\s*=\s*[^\s)]+", f"{key[len(w[1]) + 1:-1]}={left.pop(key):.9g}", line, flags=re.I)
                w = [line]
            if w[0] == opened:
                out.append(f"R_loose_{w[0]} loose_{w[0]} {w[1]} 1e11")
                w[1] = f"loose_{w[0]}"
            if w[0] == flipped:
                last = _PINS[w[0][0].upper()]
                w[1], w[last] = w[last], w[1]
            out.append(" ".join(w))
        if left:
            raise CircuitError(f"{self.title}: nothing called {', '.join(left)} to change")
        return out

    def wiring(self) -> List[str]:
        """The wiring list, one line per part or wire."""
        out = []
        for chip, (kind, pins) in self.chips.items():
            left = [h for _, h in pins if h.endswith("L")]
            out.append(f"{chip}: {kind} across the middle gap, pin 1 in {_say(left[0])}, pin 8 opposite it")
        for part, holes in self.places.items():
            kind = part[0].upper()
            if kind == "Q":
                c, b, e = map(_say, holes)
                out.append(f"{part}: collector in {c}, base in {b}, emitter in {e}")
            elif kind == "D":
                out.append(f"{part}: red LED, long leg in {_say(holes[0])}, short leg in {_say(holes[1])}")
            else:
                out.append(f"{part}: {ohms(self.value(part))} from {_say(holes[0])} to {_say(holes[1])}")
        return out + [f"Wire from {_say(a)} to {_say(b)}" for a, b in self.wires]


def _say(hole: str) -> str:
    if hole in "+-":
        return f"the {hole} rail"
    return f"row {hole[:-1]} {'left' if hole.endswith('L') else 'right'}"


def load(path) -> Circuit:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise CircuitError(f"can't read {path}: {e.strerror}") from None
    c = Circuit(title=path.stem)
    notes = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("*@"):
            notes.append(line[2:].split())
        elif line.startswith("*#"):
            raise CircuitError(f"{path.name}: '{line}' would run a command inside ngspice; take it out")
        elif not line or line.startswith("*"):
            continue
        elif line.startswith("+") and c.lines:
            c.lines[-1] += line[1:].split()
        else:
            words = line.split()
            if words[0].startswith("."):
                dot = words[0].lower()
                if dot in _DROP:
                    continue
                if dot not in _KEEP:
                    raise CircuitError(f"{path.name}: '{words[0]}' is not allowed in a circuit file")
            c.lines.append(words)
    models = {w[1] for w in c.lines if w[0].lower() == ".model"}
    known = {n for p in c.parts for n in c.nodes_of(p)} - {"0", "gnd"}
    for words in notes:
        if words:
            _note(c, path.name, words[0], words[1:], models, known)
    if not c.supply:
        raise CircuitError(f"{path.name}: say which source is the supply, for example '*@ supply V1'")
    if not c.reads:
        top = c.nodes_of(c.supply)[0]
        order = dict.fromkeys(n for p in c.parts for n in c.nodes_of(p))
        c.reads = [(n, "", "") for n in order if n in known and n != top]
    return c


def _note(c: Circuit, file: str, kind: str, a: List[str], models: Set[str], known: Set[str]) -> None:
    def part(name: str) -> str:
        if name not in c.parts:
            raise CircuitError(f"{file}: '*@ {kind}' names {name}, which is not in the netlist")
        return name

    try:
        if kind == "title":
            c.title = " ".join(a)
        elif kind == "supply":
            c.supply = part(a[0])
        elif kind == "read":
            node = a[0].lower()
            if node not in known:
                raise CircuitError(f"{file}: '*@ read' names node {a[0]}, which is not in the netlist")
            hole = a[1] if len(a) > 1 and _HOLE.fullmatch(a[1]) else ""
            c.reads.append((node, hole, " ".join(a[2 if hole else 1:])))
        elif kind == "spread":
            if a[0].split("(")[0] not in models:
                part(a[0])
            c.spreads[a[0]] = (number(a[1]), number(a[2]), " ".join(a[3:]) or a[0])
        elif kind == "tolerance":
            c.tolerances[part(a[0])] = number(a[1])
        elif kind == "fixed":
            c.fixed.add(part(a[0]))
        elif kind == "place":
            c.places[part(a[0])] = a[1:]
        elif kind == "chip":
            c.chips[a[0]] = (a[1], [tuple(p.split(":")) for p in a[2:]])
        elif kind == "wire":
            c.wires.append((a[0], a[1]))
        else:
            raise CircuitError(f"{file}: '*@ {kind}' is not something this script knows")
    except (IndexError, ValueError):
        raise CircuitError(f"{file}: '*@ {kind} {' '.join(a)}' is incomplete") from None


# ---- ngspice ---------------------------------------------------------------------------------

def find_ngspice() -> str:
    """NGSPICE_BIN, then PATH, then the usual Windows places, including the copy inside Tessera Studio."""
    chosen = os.environ.get("NGSPICE_BIN")
    if chosen:
        exe = chosen if os.path.isfile(chosen) else shutil.which(chosen)
        if exe:
            return exe
        raise CircuitError(f"NGSPICE_BIN is set to '{chosen}', and there is no ngspice there")
    for name in ("ngspice_con", "ngspice"):
        exe = shutil.which(name)
        if exe:
            return exe
    local = os.environ.get("LOCALAPPDATA")
    places = [r"C:\Spice64\bin\ngspice_con.exe", r"C:\Program Files\Spice64\bin\ngspice_con.exe"]
    if local:
        places.insert(0, os.path.join(local, "Tessera Studio", "**", "ngspice_con.exe"))
    for pattern in places:
        found = glob.glob(pattern, recursive=True)
        if found:
            return found[0]
    raise CircuitError(
        "ngspice was not found. On Windows, install the Tessera Studio app (it has ngspice inside), or get ngspice from "
        "https://ngspice.sourceforge.io/download.html and set NGSPICE_BIN to its ngspice_con.exe. On Linux: apt install ngspice."
    )


Job = Tuple[Circuit, Mapping[str, object]]


def solve(jobs: Sequence[Job], loads: Optional[Sequence[Optional[Tuple[str, float]]]] = None) -> List[Optional[Dict[str, float]]]:
    """DC voltages of the read nodes for each circuit-with-changes; None where ngspice found no answer.

    ``loads`` puts a resistor from one node to ground, the way a meter does.
    """
    exe = find_ngspice()
    loads = loads or [None] * len(jobs)
    out: List[Optional[Dict[str, float]]] = []
    for at in range(0, len(jobs), _PER_RUN):
        out += _run(exe, jobs[at:at + _PER_RUN], loads[at:at + _PER_RUN])
    return out


def _run(exe: str, jobs: Sequence[Job], loads) -> List[Optional[Dict[str, float]]]:
    deck = ["* breadboard check", ".options reltol=1e-5 abstol=1e-13 gmin=1e-13"]
    ask = []
    for i, ((c, changes), load_) in enumerate(zip(jobs, loads)):
        deck += [f".subckt b{i} unused", *c.body(changes)]
        if load_:
            deck.append(f"R_meter {load_[0]} 0 {load_[1]:.9g}")
        deck += [".ends", f"X{i} 0 b{i}"]
        for node, _, _ in c.reads:
            ask += [f"let z = v(x{i}.{node})", f"echo @@ {i} {node} $&z"]
    deck += [".control", "set numdgt=8", "op", *ask, "quit", ".endc", ".end"]
    with tempfile.TemporaryDirectory(prefix="breadboard-") as folder:
        with open(os.path.join(folder, "deck.cir"), "w", encoding="ascii", errors="replace", newline="\n") as f:
            f.write("\n".join(deck) + "\n")
        try:
            done = subprocess.run([exe, "-n", "-b", "deck.cir"], cwd=folder, capture_output=True, text=True, errors="replace",
                                  stdin=subprocess.DEVNULL, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise CircuitError(f"ngspice did not run ({exe}): {e}") from None
    got: List[Dict[str, float]] = [{} for _ in jobs]
    for line in done.stdout.splitlines():
        words = line.split()
        if len(words) == 4 and words[0] == "@@":
            got[int(words[1])][words[2]] = float(words[3])
    results = [g if len(g) == len(c.reads) else None for g, (c, _) in zip(got, jobs)]
    if len(jobs) > 1 and not any(results):  # one circuit without a DC solution spoils the run for all of them
        half = len(jobs) // 2
        return _run(exe, jobs[:half], loads[:half]) + _run(exe, jobs[half:], loads[half:])
    return results


# ---- prediction ------------------------------------------------------------------------------

@dataclass
class Prediction:
    volts: float
    half_widths: Dict[str, float]  # source of doubt -> how far it alone can move this node, in volts

    def u(self, meter_error: float) -> float:
        """Expanded uncertainty, k = 2, each source a rectangular range (ADR-005 section 1)."""
        return 2 * math.sqrt((sum(a * a for a in self.half_widths.values()) + meter_error ** 2) / 3)


def predict(c: Circuit, meter: Meter, tol_pct: float, supply: Optional[Reading] = None) -> Dict[str, Prediction]:
    base: Dict[str, object] = {}
    sources: List[Tuple[str, float, float]] = []
    if supply:
        base[c.supply] = supply.volts
        err = meter.error(supply)
        sources.append((c.supply, supply.volts - err, supply.volts + err))
    for r in c.resistors():
        t = c.tolerances.get(r, tol_pct) / 100
        sources.append((r, c.value(r) * (1 - t), c.value(r) * (1 + t)))
    sources += [(key, lo, hi) for key, (lo, hi, _) in c.spreads.items()]

    name = {c.supply: "the supply reading", **{key: what for key, (_, _, what) in c.spreads.items()}}
    nodes = [n for n, _, _ in c.reads]
    jobs: List[Job] = [(c, base)] * (1 + len(nodes))
    loads: List[Optional[Tuple[str, float]]] = [None] + [(n, meter.ohms) for n in nodes]
    for key, lo, hi in sources:
        jobs += [(c, {**base, key: lo}), (c, {**base, key: hi})]
        loads += [None, None]
    got = solve(jobs, loads)
    if not all(got):
        raise CircuitError(f"ngspice found no DC solution for '{c.title}'")
    plain = got[0]
    moved = got[1 + len(nodes):]
    return {
        n: Prediction(
            got[1 + i][n],
            {name.get(key, key): max(abs(moved[2 * k][n] - plain[n]), abs(moved[2 * k + 1][n] - plain[n])) for k, (key, _, _) in enumerate(sources)},
        )
        for i, n in enumerate(nodes)
    }


def floor_volts(c: Circuit, supply: Optional[Reading] = None) -> float:
    """2 % of the supply: 0.1 V on a 5 V circuit."""
    return 0.02 * abs(supply.volts if supply else c.value(c.supply))
