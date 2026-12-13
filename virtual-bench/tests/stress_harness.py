"""Stress and reproducer helpers (docs/audit/2026-12/ripple-stress.md).

The golden benchmark (``golden_circuits.py``) asks "does Studio get a known answer?". This module
asks "how easily does the answer move?": the same deck under other solver options, another ngspice
version, bigger or stranger inputs. Used by ``tests/test_stress.py`` and ``scripts/stress_report.py``.
Nothing here changes product code.

* ``with_solver`` / ``solver_sweep``: re-run a deck with other ``.options`` and max timestep.
* ``use_ngspice`` / ``alt_ngspice``: run with a second ngspice (``TESSERA_NGSPICE_ALT=/path/to/ngspice``).
* generators: ``divider_bank``, ``follower_chain``, ``gain_chain``, ``inverter_chain``, ``many_meas``.
* ``EDGE_DECKS``: malformed and extreme decks with what the importer and the runner should do.
"""

from __future__ import annotations

import contextlib
import os
import re
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

from golden_circuits import BY_NAME, GOLDEN_DIR, LIB

STRESS_DIR = Path(__file__).resolve().parent / "fixtures" / "stress"
#: the fan-driver turn-on spike reproducer (shared with test_pulse_zero_width.py)
FAN_SPIKE = STRESS_DIR.parent / "fan_pwm_spike.cir"
_RAMP_FIXED = "PULSE(0 1 0 {1/25k-10n} 10n 10n {1/25k})"
_RAMP_PW0 = "PULSE(0 1 0 {1/25k-10n} 10n 0 {1/25k})"
#: reproducer decks by name; ``fan_pwm_spike_pw0`` is generated (no deck in the repo may hold a zero-width PULSE)
STRESS_DECKS = ("fan_pwm_spike", "fan_pwm_spike_pw0", "buck12_pwm_load", "buck12_pwm_load_board")


def fan_spike_pw0() -> str:
    """The fan-spike deck as the dual-fan demo wrote its PWM ramp until PR 120: a PULSE width of 0.

    ngspice up to 45 steps over that ramp's reset edge and 46 on resolves it, which is the version
    difference of finding RS-1 (docs/investigations/2026-12-ngspice-pulse-zero-width.md).
    """
    text = FAN_SPIKE.read_text(encoding="utf-8")
    assert _RAMP_FIXED in text, "fan_pwm_spike.cir: the PWM ramp line changed"
    return text.replace(_RAMP_FIXED, _RAMP_PW0)


def deck_text(name: str) -> str:
    """Text of a golden circuit or a reproducer deck, by name."""
    if name in BY_NAME:
        return BY_NAME[name].path.read_text(encoding="utf-8")
    if name == "fan_pwm_spike":
        return FAN_SPIKE.read_text(encoding="utf-8")
    if name == "fan_pwm_spike_pw0":
        return fan_spike_pw0()
    return (STRESS_DIR / f"{name}.cir").read_text(encoding="utf-8")

#: Solver settings a user is likely to end up with. "dual-fan" is what the reference design ships.
SOLVERS: Dict[str, str] = {
    "ngspice default": "",
    "dual-fan": "reltol=2e-3 abstol=1n vntol=10u chgtol=1e-14 itl4=40 method=gear",
    "gear": "method=gear",
    "loose": "reltol=1e-2",
    "tight": "reltol=1e-4",
    "tight gear": "reltol=1e-4 method=gear",
}

_OPTIONS = re.compile(r"^\.options?\b", re.I)
_TRAN = re.compile(r"^\.tran\b", re.I)


def with_solver(text: str, options: Optional[str] = None, tmax: Optional[str] = None) -> str:
    """The deck with its ``.options`` replaced by ``options`` and the ``.tran`` max step by ``tmax``.

    ``options=None`` keeps the deck's own; ``""`` removes them (ngspice defaults).
    """
    out: List[str] = []
    for ln in text.splitlines():
        if options is not None and _OPTIONS.match(ln):
            continue
        if _TRAN.match(ln):
            if tmax is not None:
                tok = ln.split()
                uic = [t for t in tok[1:] if t.lower() == "uic"]
                num = [t for t in tok[1:] if t.lower() != "uic"]
                num = (num + ["0", "0"])[:3] if len(num) < 3 else num[:3]
                ln = " ".join([tok[0]] + num + [tmax] + uic)
            if options:
                out.append(f".options {options}")
        out.append(ln)
    return "\n".join(out) + "\n"


@contextlib.contextmanager
def use_ngspice(exe: Optional[str]) -> Iterator[None]:
    """Run decks with another ngspice inside the block (``None``: leave the default alone)."""
    old = os.environ.get("NGSPICE_BIN")
    if exe:
        os.environ["NGSPICE_BIN"] = exe
    try:
        yield
    finally:
        if exe:
            if old is None:
                os.environ.pop("NGSPICE_BIN", None)
            else:
                os.environ["NGSPICE_BIN"] = old


def alt_ngspice() -> Optional[str]:
    """Path of a second ngspice to compare against (``TESSERA_NGSPICE_ALT``), if it exists."""
    exe = os.environ.get("TESSERA_NGSPICE_ALT")
    return exe if exe and os.path.isfile(exe) else None


def ngspice_version(exe: Optional[str] = None) -> str:
    from virtual_bench.deck_runner import _ngspice_version
    from virtual_bench.spice_sim import _ensure_ngspice

    with use_ngspice(exe):
        return _ngspice_version(_ensure_ngspice())


def deck_files(path: Path) -> Dict[str, str]:
    text = path.read_text(encoding="utf-8")
    files = {path.name: text}
    if f".include {LIB}" in text:
        files[LIB] = (GOLDEN_DIR / LIB).read_text(encoding="utf-8")
    return files


def run_text(name: str, text: str, *, extra: Optional[Dict[str, str]] = None, timeout_s: float = 300, **kw) -> dict:
    """Run one deck text through Studio's own runner; returns the ``run_deck`` result."""
    from virtual_bench.deck_runner import run_deck

    files = {name: text}
    if f".include {LIB}" in text:
        files[LIB] = (GOLDEN_DIR / LIB).read_text(encoding="utf-8")
    files.update(extra or {})
    return run_deck(name, files, timeout_s=timeout_s, **kw)


def measure(deck: Union[Path, str], *, options: Optional[str] = None, tmax: Optional[str] = None,
            ngspice: Optional[str] = None, timeout_s: float = 300) -> Dict[str, Optional[float]]:
    """The ``.meas`` values of a deck (a file, or a name ``deck_text`` knows) under the given solver
    settings and ngspice."""
    name, raw = (deck.name, deck.read_text(encoding="utf-8")) if isinstance(deck, Path) else (f"{deck}.cir", deck_text(deck))
    text = with_solver(raw, options, tmax)
    with use_ngspice(ngspice):
        return dict(run_text(name, text, timeout_s=timeout_s)["measurements"])


def solver_sweep(path: Union[Path, str], solvers: Sequence[str] = tuple(SOLVERS), *, ngspice: Optional[str] = None,
                 timeout_s: float = 300) -> Dict[str, Dict[str, Optional[float]]]:
    return {s: measure(path, options=SOLVERS[s], ngspice=ngspice, timeout_s=timeout_s) for s in solvers}


def spread_pct(values: Sequence[Optional[float]]) -> Optional[float]:
    """(max - min) / |median| in percent: how far one metric moves across a sweep."""
    v = [x for x in values if x is not None]
    if len(v) < 2:
        return None
    mid = statistics.median(v)
    return (max(v) - min(v)) / abs(mid) * 100.0 if mid else float("inf")


# ----------------------------------------------------------------------------- generated designs


def divider_bank(n: int) -> str:
    """``n`` independent 10 k / 10 k dividers from one 5 V source (2n + 1 parts, all passive)."""
    lines = [f"* Stress: {n} independent 10k/10k dividers from one 5 V source", "VIN in 0 DC 5"]
    for i in range(n):
        lines += [f"RA{i} in d{i} 10k", f"RB{i} d{i} 0 10k"]
    lines += [".tran 10u 1m", f".meas tran vlast AVG v(d{n - 1}) FROM=0.5m TO=1m", ".end"]
    return "\n".join(lines) + "\n"


def _chain_tail(n: int) -> List[str]:
    return [".tran 2u 4m 0 2u", ".meas tran in_pp PP v(s0) FROM=2m TO=4m", f".meas tran out_pp PP v(s{n}) FROM=2m TO=4m",
            ".meas tran gain PARAM='out_pp/in_pp'", ".end"]


def _chain_head(title: str) -> List[str]:
    return [f"* Stress: {title}", f".include {LIB}", "VP vp 0 5", "VN vn 0 -5", "VIN s0 0 SIN(0 0.5 1k)"]


def follower_chain(n: int) -> str:
    """``n`` OPA172 voltage followers in series: gain 1, each stage one op-amp loop."""
    lines = _chain_head(f"chain of {n} voltage followers (gain = 1)")
    for i in range(1, n + 1):
        lines.append(f"XU{i} s{i - 1} s{i} vp vn s{i} OPA172")
    return "\n".join(lines + [f"RL s{n} 0 10k"] + _chain_tail(n)) + "\n"


def gain_chain(n: int) -> str:
    """``n`` stages of (non-inverting x2, then a 10 k / 10 k divider): gain exactly 1 per stage.

    On Rev-1 each stage becomes about one Sub-CCT, and every divider sits outside the op-amp loop,
    so each stage loses a little to the switch path: the error compounds along the chain.
    """
    lines = _chain_head(f"chain of {n} stages, each x2 then a 10k/10k divider (gain = 1)")
    for i in range(1, n + 1):
        lines += [f"XU{i} s{i - 1} n{i} vp vn o{i} OPA172", f"RG{i} n{i} 0 10k", f"RF{i} o{i} n{i} 10k",
                  f"RA{i} o{i} s{i} 10k", f"RB{i} s{i} 0 10k"]
    return "\n".join(lines + _chain_tail(n)) + "\n"


def inverter_chain(n: int) -> str:
    """``n`` unity-gain inverting OPA172 stages in series: gain (-1)^n."""
    lines = _chain_head(f"chain of {n} unity-gain inverting stages")
    for i in range(1, n + 1):
        lines += [f"XU{i} 0 n{i} vp vn s{i} OPA172", f"RI{i} s{i - 1} n{i} 10k", f"RF{i} s{i} n{i} 10k"]
    return "\n".join(lines + [f"RL s{n} 0 10k"] + _chain_tail(n)) + "\n"


def many_meas(n: int) -> str:
    """One RC with ``n`` plain ``.meas`` lines (no par())."""
    lines = ["* Stress: many .meas lines", "V1 a 0 SIN(0 1 1k)", "R1 a b 1k", "C1 b 0 100n", ".tran 10u 2m"]
    lines += [f".meas tran m{i} MAX v(b) FROM={i * 1e-6:.6g} TO=2m" for i in range(n)]
    return "\n".join(lines + [".end"]) + "\n"


def staged(text: str, profile: str):
    """parse -> map -> partition, with the time each step took: ``(dmap, spec, part, seconds)``."""
    from virtual_bench.design_ir import parse_spice_design
    from virtual_bench.design_map import map_design
    from virtual_bench.partitioner import partition_design
    from virtual_bench.spec import build_board_spec

    files = {"stress.cir": text}
    if f".include {LIB}" in text:
        files[LIB] = (GOLDEN_DIR / LIB).read_text(encoding="utf-8")
    t0 = time.perf_counter()
    design = parse_spice_design("stress.cir", files)
    t1 = time.perf_counter()
    dmap = map_design(design)
    t2 = time.perf_counter()
    spec = build_board_spec(profile)
    part = partition_design(dmap, spec)
    t3 = time.perf_counter()
    return dmap, spec, part, {"parse": t1 - t0, "map": t2 - t1, "partition": t3 - t2}


# ----------------------------------------------------------------------------- edge-case decks

_BASE = ("* edge case\nV1 a 0 DC 1\nR1 a b 1k\nR2 b 0 1k\n.tran 1u 1m\n"
         ".meas tran vb AVG v(b) FROM=0.5m TO=1m\n.end\n")


def _sub(old: str, new: str) -> Dict[str, str]:
    assert old in _BASE, old
    return {"m.cir": _BASE.replace(old, new)}


@dataclass(frozen=True)
class EdgeDeck:
    name: str
    files: Dict[str, str]
    what: str
    #: the importer must say something (warning or error) containing one of these words
    import_says: Tuple[str, ...] = ()
    #: the runner must either refuse/fail cleanly ("error") or return this ``vb`` value
    run: object = "any"


_R1 = "R1 a b 1k"

#: Decks that are wrong or extreme in one way each. The contract for all of them: the importer and
#: the runner answer within seconds, with a result or a clean refusal, never a Python traceback.
EDGE_DECKS: Tuple[EdgeDeck, ...] = (
    EdgeDeck("empty", {"m.cir": ""}, "empty file", run="error"),
    EdgeDeck("only_comment", {"m.cir": "* nothing here\n"}, "title line only", run="error"),
    EdgeDeck("no_end", _sub(".end\n", ""), "no .end line", run=0.5),
    EdgeDeck("crlf", {"m.cir": _BASE.replace("\n", "\r\n")}, "Windows line endings", run=0.5),
    EdgeDeck("bom", {"m.cir": "﻿" + _BASE}, "UTF-8 byte-order mark", run=0.5),
    EdgeDeck("tabs", {"m.cir": _BASE.replace(" ", "\t")}, "tabs instead of spaces"),
    EdgeDeck("semicolon_comment", _sub(_R1, _R1 + " ; trailing comment"), "inline ; comment", run=0.5),
    EdgeDeck("long_line", _sub(_R1, _R1 + " $ " + "x" * 1_500_000), "1.5 MB on one line", run=0.5),
    EdgeDeck("many_continuations", _sub(_R1, "R1 a b\n" + "+\n" * 20000 + "+ 1k"), "20 000 continuation lines", run=0.5),
    EdgeDeck("unicode_ref", _sub("R1", "Rµ1"), "non-ASCII reference"),
    EdgeDeck("title_is_element", {"m.cir": _BASE.split("\n", 1)[1]},
             "no title line: SPICE swallows the first element (V1) as the title", import_says=("title",)),
    EdgeDeck("duplicate_ref", _sub("R2 b 0 1k", "R1 b 0 1k"), "two parts named R1", import_says=("duplicate", "twice", "already"),
             run="error"),
    EdgeDeck("negative_r", _sub(_R1, "R1 a b -1k"), "negative resistance", import_says=("negative",)),
    EdgeDeck("huge_value", _sub(_R1, "R1 a b 1e999"), "value overflows a double", import_says=("value",)),
    EdgeDeck("nan_value", _sub(_R1, "R1 a b nan"), "value is not a number", import_says=("value",), run="error"),
    EdgeDeck("no_value", _sub(_R1, "R1 a b"), "resistor without a value", import_says=("value",)),
    EdgeDeck("one_node", _sub(_R1, "R1 a"), "resistor with one node", import_says=("node",)),
    EdgeDeck("m_is_milli", _sub(_R1, "R1 a b 1M"), "1M means 1 milliohm in SPICE", import_says=("milli", "1m")),
    EdgeDeck("no_ground", {"m.cir": _BASE.replace(" 0 ", " gnd0 ").replace(" 0\n", " gnd0\n")},
             "no node 0 anywhere", import_says=("ground", "node 0")),
    EdgeDeck("voltage_source_loop", _sub(_R1, "V2 a 0 DC 2\nR1 a b 1k"), "two sources fight over one node", run="error"),
    EdgeDeck("param_cycle", _sub(_R1, ".param x={y}\n.param y={x}\nR1 a b {x}"), ".param defined in a circle",
             import_says=("param",), run="error"),
    EdgeDeck("param_undefined", _sub(_R1, "R1 a b {nope*2}"), "undefined parameter", import_says=("param", "nope"), run="error"),
    EdgeDeck("deep_parens", _sub(_R1, "R1 a b {" + "(" * 3000 + "1k" + ")" * 3000 + "}"), "3000 nested parentheses"),
    EdgeDeck("self_subckt", _sub(_R1, ".subckt loop p q\nX1 p q loop\n.ends\nX0 a b loop"),
             "subcircuit that instantiates itself", import_says=("recurs", "itself"), run="error"),
    EdgeDeck("mutual_subckt", _sub(_R1, ".subckt aa p q\nX1 p q bb\n.ends\n.subckt bb p q\nX1 p q aa\n.ends\nX0 a b aa"),
             "two subcircuits that instantiate each other", import_says=("recurs", "itself", "each other"), run="error"),
    EdgeDeck("unterminated_subckt", _sub(_R1, ".subckt foo p q\nR1 p q 1k\nX0 a b foo"), ".subckt without .ends",
             import_says=(".ends",), run="error"),
    EdgeDeck("include_cycle", {"m.cir": _BASE.replace(_R1, ".include a.inc\n" + _R1), "a.inc": ".include b.inc\n",
                               "b.inc": ".include a.inc\n"}, "include files that include each other",
             import_says=("nested",), run="error"),
    EdgeDeck("include_self", _sub(_R1, ".include m.cir\n" + _R1), "deck includes itself", import_says=("nested",), run="error"),
    EdgeDeck("include_traversal", _sub(_R1, ".include ../../etc/passwd\n" + _R1), "include outside the upload",
             import_says=("not uploaded",), run="error"),
    EdgeDeck("long_node_name", {"m.cir": _BASE.replace(" b ", " " + "n" * 20000 + " ").replace("v(b)", "v(" + "n" * 20000 + ")")},
             "20 000-character node name"),
    EdgeDeck("tran_zero_step", _sub(".tran 1u 1m", ".tran 0 1m"), ".tran with a zero step", run="error"),
    EdgeDeck("tran_negative", _sub(".tran 1u 1m", ".tran 1u -1m"), ".tran with a negative stop time", run="error"),
    EdgeDeck("tran_garbage", _sub(".tran 1u 1m", ".tran fast long"), ".tran with words for numbers", run="error"),
    EdgeDeck("meas_missing_node", _sub("v(b)", "v(nosuch)"), ".meas on a node that does not exist", run="error"),
    EdgeDeck("meas_duplicate_name", _sub(".end\n", ".meas tran vb AVG v(a) FROM=0.5m TO=1m\n.end\n"),
             "two .meas with the same name", import_says=("vb",)),
    EdgeDeck("null_byte", _sub(_R1, _R1 + "\x00"), "NUL byte in the text", run="error"),
    EdgeDeck("bsource_div0", _sub(_R1, "B1 a b I=v(a)/(v(b)-v(b))"), "B-source dividing by zero"),
    EdgeDeck("coupled_inductors", _sub(_R1, "L1 a b 1m\nL2 b 0 1m\nK1 L1 L2 0.99"), "K coupling", run=0.5),
)

EDGE_BY_NAME = {e.name: e for e in EDGE_DECKS}


def import_report(files: Dict[str, str]) -> List[str]:
    """Every warning and error the import path reports for a deck (parse + map), lower-cased."""
    from virtual_bench.design_ir import parse_spice_design
    from virtual_bench.design_map import map_design

    design = parse_spice_design("m.cir", files)
    said = [f"{i.severity}: {i.message}" for i in design.report if i.severity in ("warning", "error")]
    dmap = map_design(design)
    said += [f"{i.severity}: {i.message}" for i in getattr(dmap, "issues", []) if i.severity in ("warning", "error")]
    return [s.lower() for s in said]


def timed(fn: Callable[[], object]) -> Tuple[object, float]:
    t0 = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - t0
