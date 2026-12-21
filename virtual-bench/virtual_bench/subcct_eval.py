"""Evaluate a partition Sub-CCT by Sub-CCT against the whole design (ADR-002 §7, issue #47).

Three runs per Sub-CCT answer "does this piece, on the board, still behave like it does inside
the design?":

* **Whole design.** The imported design, flattened, with a 0 V ammeter wherever a boundary net
  crosses from the Sub-CCT that observes it to the parts that read it. One run captures, at full
  resolution, the voltage of every net that is replayed into a Sub-CCT and the current every
  observed net delivers to the rest of the design.
* **Isolated** (``ideal`` deck). The Sub-CCT alone, its driven ports replayed from the whole run and
  its observed ports loaded like the rest of the design loads them. This checks the cut itself:
  if it differs from the whole design, the replay or the load model is not good enough.
* **Board** (``matrix`` deck). The same, through the routed, back-annotated board (switch R/C, AWG
  50 Ohm, scope 1 MOhm). Its difference from the whole design is what the board costs.

Loads: a signal port gets ``i = v/R + C dv/dt + I0`` fitted to the captured current (passive R and
C, plus a bias source); when that fit is poor, and on power ports, the captured current is
replayed as a current source instead.

Replay is open loop: every driven port is replayed from the whole run, so Sub-CCTs that feed each
other (a loop across the cut) are still each evaluated alone.

Bands: |Δ| <= 2 % PASS, <= 10 % WARN, else FAIL, on each ``.meas`` the Sub-CCT keeps and on the
normalised RMS error of each waveform it hands on. Each of those rows also carries the uncertainty of
its Δ, and the verdict uses it (ADR-005, ``uncertainty.py``): PASS only when ``|Δ| + U`` is inside
2 %, FAIL only when ``|Δ| - U`` is past 10 %, INCONCLUSIVE when the interval straddles an edge.
``nominal_verdict`` keeps the bare-band verdict.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from .band_filter import BandSettings, row_checks, spike_note
from .bench_api import VirtualBench
from .calibration import BoardCalibration
from .deck_runner import CancelFlag, DeckRejected, DeckRunError, check_cancel, run_deck
from .design_ir import _VEC_IN_EXPR, Directive, flat_deck
from .design_map import DesignMap
from .partitioner import Partition, SubCct
from .spec import CH446Q_CHIP_I_MAX, CH446Q_DESIGN_LIMIT_A, BoardSpec
from .subcct_deck import build_subcct_deck
from .uncertainty import SWITCH_CORNERS, combine, decide, deck_reltol, decision_rule, row_budget, switch_spread

__all__ = ["WholeDeck", "build_whole_deck", "fit_load", "evaluate_partition", "corner_calibrations",
           "replay_options", "PASS_PCT", "WARN_PCT"]

PASS_PCT = 2.0
WARN_PCT = 10.0
#: A signal load fit worse than this (NRMSE of the current) is replaced by a current replay.
LOAD_FIT_LIMIT = 0.10
#: Replay accuracy: PWL points within this fraction of each captured signal's swing (ripple matters).
CAPTURE_TOL = 1e-4
#: ``MINBREAK`` of a deck with replayed waveforms, as a fraction of the replayed time (:func:`replay_options`).
REPLAY_MINBREAK = 2e-12
_ANALYSES = (".tran", ".ac", ".dc", ".op", ".noise", ".tf", ".sens", ".pz", ".disto")


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_") or "n"


@dataclass
class WholeDeck:
    text: str
    #: boundary net -> the vector that is replayed into a driven port
    drive_vec: Dict[str, str] = field(default_factory=dict)
    #: (observing Sub-CCT, net) -> ammeter currents (sum = current the net hands to other parts)
    load_vecs: Dict[Tuple[int, str], List[str]] = field(default_factory=dict)
    meas: List[str] = field(default_factory=list)

    def captures(self) -> List[str]:
        out = list(self.drive_vec.values())
        for vs in self.load_vecs.values():
            out.extend(vs)
        return list(dict.fromkeys(out))


def _net_node(dmap: DesignMap, net: str) -> str:
    n = dmap.nets.get(net)
    if n is None:
        return net
    return net if net in n.members else (sorted(n.members)[0] if n.members else net)


def build_whole_deck(dmap: DesignMap, part: Partition, *, analyses: Optional[Sequence[str]] = None) -> WholeDeck:
    """The flattened design with ammeters at every observed boundary net."""
    flat = dmap.flat
    members: Dict[int, Set[str]] = {sc.index: set(sc.refs) | set(sc.attached) for sc in part.subccts}
    deck = WholeDeck(text="")
    rename: Dict[str, Dict[str, str]] = {}  # leaf ref -> {node: new node}
    ammeters: List[str] = []
    for sc in part.subccts:
        for p in sc.ports:
            net, kind = p["net"], p["kind"]
            if p["direction"] == "drive":
                deck.drive_vec.setdefault(net, f"v({_net_node(dmap, net)})")
                continue
            if p["direction"] != "observe" or kind not in ("signal", "power") or net not in dmap.nets:
                continue
            net_nodes = set(dmap.nets[net].members)
            mine: Set[str] = set()
            theirs: Dict[str, List[str]] = {}
            for lf in flat.leaves:
                hit = [n for n in lf.nodes if n in net_nodes]
                if not hit:
                    continue
                if lf.ref in members[sc.index]:
                    mine.update(hit)
                else:
                    for n in hit:
                        theirs.setdefault(n, []).append(lf.ref)
            vecs: List[str] = []
            for k, node in enumerate(sorted(n for n in theirs if n in mine)):
                split = f"{node}__o{sc.index}"
                for ref in theirs[node]:
                    rename.setdefault(ref, {})[node] = split
                name = f"VAM_{_safe(net)}_o{sc.index}_{k}"
                ammeters.append(f"{name} {node} {split} 0")
                vecs.append(f"i({name.lower()})")
            deck.load_vecs[(sc.index, net)] = vecs
            deck.drive_vec.setdefault(net, f"v({_net_node(dmap, net)})")

    leaves = []
    for lf in flat.leaves:
        rn = rename.get(lf.ref)
        if not rn:
            leaves.append(lf)
            continue
        if lf.kind == "A":
            line = re.sub(r"(?<![\w.])(" + "|".join(re.escape(n) for n in rn) + r")(?![\w.])",
                          lambda m: rn[m.group(1)], lf.line, flags=re.I)
        else:
            parts = lf.line.split(None, len(lf.nodes) + 1)
            nodes = [rn.get(n, n) for n in lf.nodes]
            line = " ".join([parts[0], *nodes] + parts[len(lf.nodes) + 1:])
        leaves.append(type(lf)(**{**lf.__dict__, "line": line, "nodes": [rn.get(n, n) for n in lf.nodes]}))

    directives: List[Directive] = []
    for d in dmap.design.directives:
        if d.keyword in (".save", ".probe", ".print", ".plot"):
            continue
        if analyses is not None and d.keyword in _ANALYSES:
            continue
        if d.keyword in (".meas", ".measure"):
            toks = d.text.split()
            if len(toks) > 2:
                deck.meas.append(toks[2].lower())
        directives.append(d)
    extra = list(ammeters)
    if analyses is not None:
        extra = list(analyses) + extra
    title = f"* {dmap.design.title.lstrip('* ').strip() or 'design'}: whole design, boundary ammeters (Tessera stage 5)"
    for net in coupled_rails(dmap, part):
        deck.drive_vec.setdefault(net, f"v({_net_node(dmap, net)})")
    deck.text = flat_deck(dmap.design, flat, leaves=leaves, extra_lines=extra, directives=directives, title=title)
    return deck


def coupled_rails(dmap: DesignMap, part: Partition) -> Dict[str, List[int]]:
    """Supply nets that are not boundary ports but feed parts of several Sub-CCTs (a shared 24 V
    input, an LDO rail): in the whole design every Sub-CCT's load moves them, so each Sub-CCT run
    replays them from the whole run (on the bench they are bench rails). Net -> Sub-CCTs that get it."""
    ports = {p["net"] for sc in part.subccts for p in sc.ports}
    group_of = dict(part.assign)
    touch: Dict[str, Set[int]] = {}
    for lf in dmap.flat.leaves:
        g = group_of.get(lf.ref)
        if g is None:
            continue
        for nd in lf.nodes:
            net = dmap.node_net.get(nd)
            if net is not None:
                touch.setdefault(net, set()).add(g)
    out: Dict[str, List[int]] = {}
    for net, n in dmap.nets.items():
        if n.kind not in ("rail", "power") or net in ports or len(touch.get(net, ())) < 2:
            continue
        out[net] = sorted(touch[net])
    return out


def _produces(dmap: DesignMap, members: Set[str], net: str) -> bool:
    """A part of the Sub-CCT drives the net (a regulator output): its own behaviour is under test."""
    for ref in members:
        p = dmap.part(ref)
        if p is None:
            continue
        for i, nd in enumerate(p.nodes):
            if dmap.node_net.get(nd) == net and i < len(p.directions) and p.directions[i] == "out":
                return True
    return False


def _ideal_source_on(dmap: DesignMap, members: Set[str], net: str) -> bool:
    nodes = set(dmap.nets[net].members) if net in dmap.nets else {net}
    for lf in dmap.flat.leaves:
        if lf.ref not in members or not (set(lf.nodes[:2]) & nodes):
            continue
        if lf.kind in ("V", "E", "H") or (lf.kind == "B" and re.search(r"\bv\s*=", lf.line, re.I)):
            return True
    return False


# ---------------------------------------------------------------------------- waveform helpers


def _wave(cap: Optional[dict]) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    if not cap:
        return None
    if "value" in cap:
        return np.array([0.0]), np.array([float(cap["value"])])
    return np.asarray(cap["t"], dtype=float), np.asarray(cap["y"], dtype=float)


def _on(t: np.ndarray, w: Tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    return np.interp(t, w[0], w[1])


def _pwl(t: np.ndarray, y: np.ndarray) -> str:
    if len(t) == 1:
        return f"DC {y[0]:.6g}"
    return "PWL(" + " ".join(f"{a:.9g} {b:.6g}" for a, b in zip(t, y)) + ")"


def replay_options(directives: Sequence[Directive], t_end: float) -> List[str]:
    """The ``.options`` line a deck needs when it replays waveforms that run until ``t_end``.

    ngspice stops on every PWL corner, and each source asks for its next one as ``now + corner - now0``.
    Two sources that reach the same corner from different previous corners therefore ask for it a rounding
    error apart, and ngspice merges the two only when they are closer than MINBREAK. Its default is
    1e-10 x TMAX, 1e-17 s for a 100 ns TMAX, which past 31.25 ms (2^-5 s) is less than that rounding
    error (1.39e-17 s). The corner then stays queued twice and the step between the two is too short to
    advance the time at all; a capacitor on a replayed source sees dv/dt out of rounding noise and the run
    stops with "Timestep too small" (dual-fan S1, through CPAR).

    ``REPLAY_MINBREAK x t_end`` is the default ngspice would use for TMAX = TSTOP / 50: thousands of times
    the rounding error of the time value, and far below the picoseconds between real corners. A design that
    sets its own MINBREAK keeps it.
    """
    if t_end <= 0:
        return []
    if any(d.keyword in (".options", ".option", ".opt") and re.search(r"\bminbreak\b", d.text, re.I) for d in directives):
        return []
    return [f".options minbreak={REPLAY_MINBREAK * t_end:.3g}"]


def _lstsq(cols: List[np.ndarray], y: np.ndarray) -> np.ndarray:
    A = np.column_stack(cols)
    scale = np.linalg.norm(A, axis=0)
    scale[scale == 0] = 1.0
    sol, *_ = np.linalg.lstsq(A / scale, y, rcond=None)
    return sol / scale


def _cumtrapz(t: np.ndarray, y: np.ndarray) -> np.ndarray:
    return np.concatenate(([0.0], np.cumsum(np.diff(t) * (y[1:] + y[:-1]) / 2)))


def _model_current(t: np.ndarray, v: np.ndarray, m: dict) -> np.ndarray:
    """Current the fitted load draws for ``v(t)`` (parallel G, series Rs-Cs branch, bias I0)."""
    i = m["G"] * v + m["I0"]
    if m.get("Cs"):
        tau = m["Rs"] * m["Cs"]
        ib = np.zeros_like(v)
        for n in range(1, len(t)):  # trapezoidal step of tau di/dt + i = Cs dv/dt
            h = t[n] - t[n - 1]
            ib[n] = ((tau / h - 0.5) * ib[n - 1] + m["Cs"] * (v[n] - v[n - 1]) / h) / (tau / h + 0.5)
        i = i + ib
    elif m.get("C"):
        i = i + m["C"] * np.gradient(v, t)
    return i


def fit_load(t: np.ndarray, v: np.ndarray, i: np.ndarray) -> dict:
    """Fit the downstream input impedance seen at a cut: ``G`` parallel, a series ``Rs``-``Cs`` branch
    (or a plain parallel ``C``), and a bias current ``I0``, so ``i + tau di/dt = G v + k1 dv/dt + I0``.

    The fit runs on the integrated equation (no derivatives of sampled data) on a uniform grid.
    Returns the element values and the NRMSE of the model's current against ``i``.
    """
    if len(t) < 8 or t[-1] <= t[0]:
        g = float(i[-1] / v[-1]) if len(v) and abs(v[-1]) > 1e-9 and i[-1] / v[-1] > 0 else 0.0
        return {"G": g, "C": 0.0, "Rs": 0.0, "Cs": 0.0, "I0": float(i[-1] - g * v[-1]) if len(v) else 0.0, "nrmse": 0.0}
    n = int(min(20000, max(2000, len(t))))
    tu = np.linspace(t[0], t[-1], n)
    vu, iu = np.interp(tu, t, v), np.interp(tu, t, i)
    Q, P, one = _cumtrapz(tu, iu), _cumtrapz(tu, vu), np.ones_like(tu)
    tt = tu - tu[0]
    cands: List[dict] = []
    # Q = -tau i + G P + k1 v + I0 t + d
    tau, G, k1, I0, _d = _lstsq([-iu, P, vu, tt, one], Q)
    if tau > 0 and G >= 0:
        Cs = k1 - tau * G
        if Cs > 0:
            cands.append({"G": float(G), "C": 0.0, "Rs": float(tau / Cs), "Cs": float(Cs), "I0": float(I0)})
    # tau = 0: Q = G P + C v + I0 t + d
    G0, C0, I00, _d0 = _lstsq([P, vu, tt, one], Q)
    cands.append({"G": max(float(G0), 0.0), "C": max(float(C0), 0.0), "Rs": 0.0, "Cs": 0.0, "I0": float(I00)})
    span = max(float(np.ptp(iu)), float(np.max(np.abs(iu))) * 0.05, 1e-9)
    best = None
    for m in cands:
        err = float(np.sqrt(np.mean((_model_current(tu, vu, m) - iu) ** 2)) / span)
        m["nrmse"] = err
        if best is None or err < best["nrmse"]:
            best = m
    return best  # type: ignore[return-value]


def _load_lines(net: str, v: Tuple[np.ndarray, np.ndarray], currents: List[Tuple[np.ndarray, np.ndarray]],
                kind: str) -> Tuple[List[str], dict]:
    t = np.unique(np.concatenate([v[0]] + [c[0] for c in currents]))
    i = sum((_on(t, c) for c in currents), np.zeros_like(t))
    if not np.any(np.abs(i) > 1e-12):
        return [], {"model": "none", "note": "no current crosses the cut"}
    if kind == "signal":
        fit = fit_load(t, _on(t, v), i)
        if fit["nrmse"] <= LOAD_FIT_LIMIT:
            lines = []
            if fit["G"] > 1e-15:
                lines.append(f"R_LD_{{name}} {{node}} 0 {1.0 / fit['G']:.6g}")
            if fit["Cs"] > 1e-16:
                lines.append(f"R_LDS_{{name}} {{node}} ld_{{name}} {fit['Rs']:.6g}")
                lines.append(f"C_LDS_{{name}} ld_{{name}} 0 {fit['Cs']:.6g}")
            elif fit["C"] > 1e-16:
                lines.append(f"C_LD_{{name}} {{node}} 0 {fit['C']:.6g}")
            if abs(fit["I0"]) > 1e-12:
                lines.append(f"I_LD_{{name}} {{node}} 0 DC {fit['I0']:.6g}")
            return lines, {"model": "rc", "R": (1.0 / fit["G"]) if fit["G"] > 1e-15 else None,
                           "Rs": fit["Rs"] or None, "Cs": fit["Cs"] or None, "C": fit["C"] or None,
                           "I0": fit["I0"], "fit_nrmse": round(fit["nrmse"], 4)}
        note = f"R/C fit off by {fit['nrmse'] * 100:.0f} %, current replayed"
    else:
        note = "power: current replayed"
    from .deck_runner import compress_pwl

    span = float(np.ptp(i)) or float(np.max(np.abs(i)))
    tc, ic = compress_pwl(t, i, max(span * CAPTURE_TOL, 1e-12))
    return [f"I_LD_{{name}} {{node}} 0 {_pwl(tc, ic)}"], {"model": "current", "points": int(len(tc)), "note": note}


def _compare(whole: Tuple[np.ndarray, np.ndarray], got: Tuple[np.ndarray, np.ndarray]) -> Tuple[float, float]:
    """NRMSE (%) of ``got`` against ``whole`` over their common time span, and ``got``'s mean."""
    if len(whole[0]) == 1 or len(got[0]) == 1:
        a, b = float(whole[1][-1]), float(got[1][-1])
        return abs(b - a) / max(abs(a), 1e-6) * 100.0, b
    lo, hi = max(whole[0][0], got[0][0]), min(whole[0][-1], got[0][-1])
    t = np.unique(np.concatenate([whole[0], got[0]]))
    t = t[(t >= lo) & (t <= hi)]
    if len(t) < 2:
        return float("nan"), float("nan")
    a, b = _on(t, whole), _on(t, got)
    wt = np.gradient(t)
    span = max(float(np.ptp(a)), abs(float(np.average(a, weights=wt))), 1e-6)
    return float(np.sqrt(np.average((b - a) ** 2, weights=wt)) / span * 100.0), float(np.average(b, weights=wt))


def _mean(w: Tuple[np.ndarray, np.ndarray]) -> float:
    if len(w[0]) == 1:
        return float(w[1][0])
    return float(np.average(w[1], weights=np.gradient(w[0])))


#: Scorecard label of each run mode (a run that fails shows as a FAIL row with this label).
RUN_LABELS = {"ideal": "Isolated run", "matrix": "Board run"}


def verdict(delta_pct: Optional[float]) -> str:
    if delta_pct is None or not math.isfinite(delta_pct):
        return "N/A"
    a = abs(delta_pct)
    return "PASS" if a <= PASS_PCT else "WARN" if a <= WARN_PCT else "FAIL"


def _pct(got: Optional[float], ref: Optional[float]) -> Optional[float]:
    if got is None or ref is None:
        return None
    return (got - ref) / max(abs(ref), 1e-9) * 100.0


def _overall(target: dict, rows: Sequence[dict]) -> None:
    """Set ``target``'s verdict from its rows': the worst, with ``verdict_range`` when INCONCLUSIVE."""
    v, rng = combine((r["verdict"], r.get("verdict_range")) for r in rows)
    target["verdict"] = v
    if rng:
        target["verdict_range"] = rng
    else:
        target.pop("verdict_range", None)


def corner_calibrations(profile_id: str) -> Dict[str, BoardCalibration]:
    """Board calibrations that put every fabric switch with corner data at its typical and its hot R."""
    return {
        name: BoardCalibration(profile_id=profile_id, board_serial=f"corner-{name}", source="corner",
                               notes=f"switch corner '{name}' (ADR-005)",
                               switch_r_on={m: (c.low if name == "typ" else c.high) for m, c in SWITCH_CORNERS.items()})
        for name in ("typ", "hot")
    }


def _corner_value(run: dict, name: str, banded: bool, cleaned: bool) -> Optional[float]:
    """A corner run's value for a row, read the same way the row's board value was (band, clean, raw)."""
    e = (run.get("band") or {}).get(name) or {}
    if banded:
        return e.get("value")
    if cleaned and e.get("clean") is not None:
        return e["clean"]
    return run["meas"].get(name)


def _ideal_on_board(dmap: DesignMap, sc: SubCct) -> Tuple[Dict[str, List[str]], Set[str]]:
    """Nets a board-run part touches without going through the bench (net -> why), and those parts."""
    pl = sc.placement
    nets: Dict[str, List[str]] = {}
    parts: Set[str] = set()
    if pl is None:
        return nets, parts
    skipped = [r for r in sc.refs if (dmap.part(r) is not None and dmap.part(r).cls == "SKIPPED")]  # type: ignore[union-attr]
    for ref in [r for r, site in pl.sites.items() if site.get("type") == "blank"] + skipped:
        p = dmap.part(ref)
        if p is None:
            continue
        parts.add(ref.lower())
        for nd in p.nodes:
            net = dmap.node_net.get(nd)
            if net is not None and dmap.nets[net].kind not in ("ground", "rail"):
                nets.setdefault(net, []).append(f"{ref} is simulated with its model, not wired on the bench")
    for t in pl.taps:
        if t.get("sim_only") and t.get("role") in ("drive", "dc") and t.get("reason") != "boundary port":
            nets.setdefault(t["net"], []).append(f"{t['reason']} has no instrument, so it is an ideal source")
    return nets, parts


# ---------------------------------------------------------------------------- switch stress


def switch_stress(stress: Sequence[dict], meas: Dict[str, Optional[float]]) -> Tuple[List[dict], Optional[dict]]:
    """Simulated switch currents of the board run against the switch ratings (audit SIM-03, G-2).

    ERC before a run only knows declared currents; the board run knows the real ones. A switch whose
    continuous current (RMS over a transient, the value of a DC sweep point) passes its rating FAILs
    the Sub-CCT, a peak over its peak rating or a CH446Q above its design limit WARNs, and so does a CH446Q chip
    whose switches add up past its per-chip total. Returns (rows for the failures and warnings, the
    worst switch).
    """
    rows: List[dict] = []
    worst: Optional[dict] = None
    per_bank: Dict[str, List[Tuple[str, float]]] = {}
    for e in stress:
        peak = meas.get(e["meas"])
        rms = meas.get(e["meas_rms"]) if e.get("meas_rms") else peak
        if peak is None or rms is None:
            continue
        cont, limit = abs(rms), float(e["limit_a"])
        peak_limit = float(e.get("peak_limit_a") or limit)
        if e.get("bank"):
            per_bank.setdefault(e["bank"], []).append((f"{e['net']} at {e['endpoint']}", cont))
        info = {"net": e["net"], "endpoint": e["endpoint"], "switch": e["switch"], "continuous_a": cont,
                "peak_a": abs(peak), "limit_a": limit}
        if worst is None or cont / limit > worst["continuous_a"] / worst["limit_a"]:
            worst = info
        v = None
        if cont > limit:
            v = "FAIL"
        elif abs(peak) > peak_limit or (e["switch"] == "CH446Q_PASS" and cont > CH446Q_DESIGN_LIMIT_A):
            v = "WARN"
        if v:
            rows.append({"id": f"switch:{e['endpoint']}:{e['net']}", "label": f"I {e['net']} @ {e['endpoint']}",
                         "kind": "stress", "unit": "A", "whole": None, "isolated": None, "matrix": cont,
                         "iso_delta_pct": None, "delta_pct": None, "verdict": v,
                         "note": f"{e['switch']} carries {cont * 1e3:.1f} mA continuous, {abs(peak) * 1e3:.1f} mA peak "
                                 f"in the board run; rated {limit * 1e3:.0f} mA"
                                 + (f", {peak_limit * 1e3:.0f} mA in short peaks" if peak_limit > limit else "")
                                 + (f" (design limit {CH446Q_DESIGN_LIMIT_A * 1e3:.0f} mA)" if e["switch"] == "CH446Q_PASS" else "")
                                 + (". Keep this path on a project tile, or split the load."
                                    if e["switch"] in ("POWER_RELAY", "POWER_SENSE") else
                                    ". Move the load to a Power Zone path or a project tile.")})
    for bank, loads in sorted(per_bank.items()):
        total = sum(a for _w, a in loads)
        if total > CH446Q_CHIP_I_MAX:
            rows.append({"id": f"chip:{bank}", "label": f"I {bank} total", "kind": "stress", "unit": "A", "whole": None,
                         "isolated": None, "matrix": total, "iso_delta_pct": None, "delta_pct": None, "verdict": "FAIL",
                         "note": f"CH446Q {bank} carries {total * 1e3:.0f} mA over {len(loads)} switches; the chip "
                                 f"is rated {CH446Q_CHIP_I_MAX * 1e3:.0f} mA in total."})
    return rows, worst


# ---------------------------------------------------------------------------- evaluation


def evaluate_partition(
    dmap: DesignMap,
    spec: BoardSpec,
    part: Partition,
    *,
    analyses: Optional[Sequence[str]] = None,
    subccts: Optional[Sequence[int]] = None,
    modes: Sequence[str] = ("ideal", "matrix"),
    timeout_s: Optional[float] = None,
    progress: Optional[Callable[[str, int, int], None]] = None,
    cancel: Optional[CancelFlag] = None,
    band: Optional[object] = None,
    corners: bool = False,
) -> dict:
    """Run the whole design and every Sub-CCT (isolated and on the board) and score the differences.

    Every scored row carries ``uncertainty`` (``U_pct`` and its budget) and a verdict from the
    decision rule in ``report["decision_rule"]`` (ADR-005); ``corners`` runs each board deck twice more,
    with the fabric switches at their typical and hot on-resistance, and uses that range in place of
    the linear estimate.

    ``band``: a :class:`~virtual_bench.band_filter.BandSettings` (or its dict). PP and RMS rows are
    then scored on values recomputed through that band in every run; rows keep ngspice's own values
    under ``raw``.

    ``progress(label, done, total)`` is called before each ngspice run (``done`` runs finished so far)
    and once more with ``done == total`` at the end. ``cancel``: see ``run_deck``; a cancelled
    evaluation raises DeckCancelled and returns nothing.
    """
    wanted = set(subccts) if subccts else None
    per_sc = len(modes) + (2 if corners and "matrix" in modes else 0)
    total = 1 + sum(per_sc for sc in part.subccts if sc.fits and (wanted is None or sc.index in wanted))
    done = [0]

    def say(label: str) -> None:
        check_cancel(cancel)
        if progress is not None:
            progress(label, done[0], total)
        done[0] += 1

    t_start = time.perf_counter()
    bs: Optional[BandSettings] = band if isinstance(band, BandSettings) else BandSettings.from_dict(band)  # type: ignore[arg-type]
    if not bs.active:
        bs = None
    whole = build_whole_deck(dmap, part, analyses=analyses)
    say("whole design")
    try:
        wres = run_deck("whole.cir", {"whole.cir": whole.text}, capture=whole.captures(), signals=whole.captures()[:1] or None,
                        timeout_s=timeout_s, capture_tol=CAPTURE_TOL, cancel=cancel, internal=True, band=bs)
    except (DeckRejected, DeckRunError) as e:
        raise DeckRunError(f"The whole design did not run with boundary ammeters: {e}") from e
    wband: Dict[str, dict] = dict(wres.get("band_measurements", {}))  # type: ignore[arg-type]
    caps: Dict[str, dict] = wres.get("captures", {})  # type: ignore[assignment]
    wmeas: Dict[str, Optional[float]] = dict(wres["measurements"])  # type: ignore[arg-type]
    wfail: Dict[str, str] = dict(wres.get("meas_errors", {}))  # type: ignore[arg-type]

    report: dict = {
        "format": "tessera.evaluation", "version": 1, "profile": part.profile,
        "bands": {"pass_pct": PASS_PCT, "warn_pct": WARN_PCT},
        "decision_rule": decision_rule(PASS_PCT, WARN_PCT),
        "corners": bool(corners and "matrix" in modes),
        "whole": {"elapsed_s": wres["elapsed_s"], "measurements": wmeas, "ngspice": wres.get("ngspice_version"),
                  "meas_errors": wfail, **({"band_measurements": wband} if wband else {})},
        "band": bs.to_dict() if bs else None,
        "analyses": list(analyses) if analyses is not None else [d.text for d in dmap.design.directives if d.keyword in _ANALYSES],
        "subccts": [],
    }
    reads = _meas_reads(dmap)
    count: Dict[str, int] = {}
    for sc in part.subccts:
        for r in set(sc.refs) | set(sc.attached):
            count[r.lower()] = count.get(r.lower(), 0) + 1
    shared = {r for r, n in count.items() if n > 1}
    rails = coupled_rails(dmap, part)
    for sc in part.subccts:
        if wanted is not None and sc.index not in wanted:
            continue
        report["subccts"].append(_evaluate_one(dmap, spec, sc, whole, caps, wmeas, analyses, modes, timeout_s, say,
                                               reads, shared, rails, cancel, wfail, bs, wband, corners))
    _overall(report, report["subccts"])
    if progress is not None:
        progress("done", total, total)
    report["elapsed_s"] = round(time.perf_counter() - t_start, 2)
    return report


def _meas_reads(dmap: DesignMap) -> Dict[str, Tuple[Set[str], Set[str]]]:
    """.meas name -> (nets it reads through v(), elements it reads through i())."""
    out: Dict[str, Tuple[Set[str], Set[str]]] = {}
    for d in dmap.design.directives:
        if d.keyword not in (".meas", ".measure"):
            continue
        toks = d.text.split()
        if len(toks) < 3:
            continue
        nets: Set[str] = set()
        elems: Set[str] = set()
        for m in _VEC_IN_EXPR.finditer(d.text):
            if m.group(1).lower() == "i":
                elems.add(m.group(2).lower())
                continue
            for nd in (m.group(2), m.group(3)):
                if nd:
                    nets.add(dmap.node_net.get(nd.lower(), nd.lower()))
        out[toks[2].lower()] = (nets, elems)
    return out


def _evaluate_one(dmap: DesignMap, spec: BoardSpec, sc: SubCct, whole: WholeDeck, caps: Dict[str, dict],
                  wmeas: Dict[str, Optional[float]], analyses: Optional[Sequence[str]], modes: Sequence[str],
                  timeout_s: Optional[float], say: Callable[[str], None],
                  reads: Optional[Dict[str, Tuple[Set[str], Set[str]]]] = None, shared: Set[str] = frozenset(),
                  rails: Optional[Dict[str, List[int]]] = None, cancel: Optional[CancelFlag] = None,
                  wfail: Optional[Dict[str, str]] = None, band: Optional[BandSettings] = None,
                  wband: Optional[Dict[str, dict]] = None, corners: bool = False) -> dict:
    out: dict = {"index": sc.index, "name": sc.name, "rows": [], "ports": [], "notes": [], "runs": {}}
    if not sc.fits:
        out["verdict"] = "N/A"
        out["notes"].append(f"{sc.name} does not fit the board, so it was not evaluated.")
        return out

    stimuli: Dict[str, str] = {}
    loads: Dict[str, List[str]] = {}
    t_end = 0.0  # how long the replayed waveforms run
    for p in sc.ports:
        net = p["net"]
        info = {"net": net, "direction": p["direction"], "kind": p["kind"], "tap": p.get("tap"),
                "sim_only": bool(p.get("sim_only"))}
        if p["direction"] == "drive":
            w = _wave(caps.get(whole.drive_vec.get(net, "")))
            if w is None:
                info["replay"] = "missing"
                out["notes"].append(f"{net}: nothing captured to replay, driven with its default.")
            else:
                stimuli[net] = _pwl(*w)
                t_end = max(t_end, float(w[0][-1]))
                info["replay"] = {"points": int(len(w[0]))}
                if p.get("model"):
                    info["replay"]["model"] = p["model"]
        elif p["direction"] == "observe" and p["kind"] in ("signal", "power"):
            v = _wave(caps.get(whole.drive_vec.get(net, "")))
            cur = [w for w in (_wave(caps.get(c)) for c in whole.load_vecs.get((sc.index, net), [])) if w is not None]
            if v is not None and cur:
                lines, desc = _load_lines(net, v, cur, p["kind"])
                if lines:
                    loads[net] = lines
                    if desc["model"] == "current":
                        t_end = max(t_end, float(v[0][-1]))
                info["load"] = desc
        if info["sim_only"] and p["kind"] != "coupling":  # a coupling port is a simulation-only replay by design
            out["notes"].append(f"{net}: SIM-ONLY port (no free instrument), so the bench cannot replay it.")
        if p["direction"] == "bidir":
            out["notes"].append(f"{net}: bus across the cut is not replayed; it floats in this Sub-CCT.")
        out["ports"].append(info)

    rail_src: Dict[str, str] = {}
    members = set(sc.refs) | set(sc.attached)
    for net, groups in (rails or {}).items():
        if sc.index not in groups or _ideal_source_on(dmap, members, net) or _produces(dmap, members, net):
            continue
        w = _wave(caps.get(whole.drive_vec.get(net, "")))
        if w is None:
            continue
        rail_src[net] = _pwl(*w)
        t_end = max(t_end, float(w[0][-1]))
        out["ports"].append({"net": net, "direction": "drive", "kind": "rail", "tap": "rail", "sim_only": False,
                             "replay": {"points": int(len(w[0]))}})
    results: Dict[str, dict] = {}

    def run_one(mode: str, key: str, bench: Optional[VirtualBench] = None) -> Optional[dict]:
        say(f"{sc.name} {key}")
        try:
            deck = build_subcct_deck(dmap, spec, sc, mode=mode, stimuli=stimuli, loads=loads, analyses=analyses,
                                     rails=rail_src, bench=bench,
                                     extra_lines=replay_options(dmap.design.directives, t_end))
        except ValueError as e:
            out["notes"].append(f"{key}: {e}")
            out["runs"][key] = {"ok": False, "error": str(e)[:2000]}
            return None
        probes = {}
        for p in sc.ports:
            if p["direction"] == "observe" and p["kind"] in ("signal", "power") and p["net"] in deck.probe:
                probes[p["net"]] = f"v({deck.probe[p['net']].lower()})"
        try:
            res = run_deck(f"{sc.name}_{key}.cir", {f"{sc.name}_{key}.cir": deck.text},
                           capture=list(probes.values()), signals=list(probes.values())[:1] or None, timeout_s=timeout_s,
                           cancel=cancel, internal=True, band=band)
        except (DeckRejected, DeckRunError) as e:
            out["notes"].append(f"{key} run failed: {str(e).splitlines()[0]}")
            out["runs"][key] = {"ok": False, "error": str(e)[:2000]}
            return None
        out["runs"][key] = {"ok": True, "elapsed_s": res["elapsed_s"], "meas_kept": list(deck.meas),
                            "dropped": list(deck.dropped)}
        return {"meas": res["measurements"], "caps": res.get("captures", {}), "probes": probes, "deck": deck,
                "errors": res.get("meas_errors", {}), "band": res.get("band_measurements", {})}

    for mode in modes:
        got = run_one(mode, mode)
        if got is not None:
            results[mode] = got
    # Opt-in switch corners (ADR-005): the board run again with every fabric switch at its 25 °C
    # typical and its 85 °C maximum on-resistance, so the verdict's switch term is a simulated range.
    corner_res: Dict[str, dict] = {}
    if corners and "matrix" in results:
        if results["matrix"]["deck"].calibrated:
            out["notes"].append("Switch corners skipped: this board's switch resistance is measured (calibration), "
                                "so only its temperature drift is left in the uncertainty.")
        else:
            for cname, cal in corner_calibrations(spec.profile_id).items():
                got = run_one("matrix", f"matrix_{cname}", VirtualBench(spec, calibration=cal))
                if got is not None:
                    corner_res[cname] = got

    # Parts and sources the bench does not wire (blank tiles, sources with no instrument) are in
    # the board run as ideal models: say so on every row that reads them (audit G-1, G-3).
    ideal_nets, ideal_parts = _ideal_on_board(dmap, sc)
    for link in (sc.placement.sim_links if sc.placement else []):
        msg = f"{link.get('ref') or link.get('net')}: {link['reason']}"
        if msg not in out["notes"]:
            out["notes"].append(msg)
    iso, mat = results.get("ideal"), results.get("matrix")
    driven = {p["net"] for p in sc.ports if p["direction"] == "drive"} | set(rail_src)
    kept = list(dict.fromkeys((iso or mat or {"deck": None})["deck"].meas if (iso or mat) else []))  # type: ignore[union-attr]
    # What the verdict uncertainty needs from this Sub-CCT's runs (ADR-005)
    spread = switch_spread(mat["deck"].switch_models, calibrated=mat["deck"].calibrated) if mat else None
    reltol = deck_reltol(whole.text, *(r["deck"].text for r in results.values()))
    out["uncertainty"] = {"switch": spread, "reltol": reltol, "corners": sorted(corner_res)}

    def judge(row: dict, judged: Optional[float], corner_deltas: Optional[Dict[str, Optional[float]]] = None,
              spike: Optional[dict] = None, spike_removed: bool = False, idealised: bool = False) -> None:
        """Attach the row's uncertainty budget and replace its bare-band verdict by the decision rule's."""
        budget = row_budget(judged, board=mat is not None, iso_delta_pct=row.get("iso_delta_pct"), has_isolated=iso is not None,
                            spread=spread, corner_deltas=corner_deltas, reltol=reltol, spike=spike,
                            spike_removed=spike_removed, whole=row.get("whole"))
        if budget is None:
            return
        if idealised:
            budget.setdefault("missing", []).append("idealised parts")
        row["uncertainty"] = budget
        row["nominal_verdict"] = row["verdict"]
        row["verdict"], rng = decide(judged, budget["U_pct"], PASS_PCT, WARN_PCT)
        if rng:
            row["verdict_range"] = rng

    for name in kept:
        w = wmeas.get(name)
        vi = iso["meas"].get(name) if iso else None
        vm = mat["meas"].get(name) if mat else None
        raw = None
        unbanded = banded = cleaned = False
        wb = (wband or {}).get(name)
        if wb is not None and wb.get("value") is not None:
            # scored through the band; ngspice's own values stay under "raw"
            raw = {"whole": w, "isolated": vi, "matrix": vm}
            banded = True
            w = wb["value"]
            vi = (iso["band"].get(name) or {}).get("value") if iso else None
            vm = (mat["band"].get(name) or {}).get("value") if mat else None
            if (vi is None and raw["isolated"] is not None) or (vm is None and raw["matrix"] is not None):
                # a run without the waveform: score the row on ngspice's values rather than half banded
                w, vi, vm = raw["whole"], raw["isolated"], raw["matrix"]
                raw = None
                unbanded, banded = True, False
        checks = row_checks(name, {"whole": wband, "isolated": iso["band"] if iso else None,
                                   "board": mat["band"] if mat else None})
        if raw is None and checks["clean"]:
            # ngspice wrote rows at one instant (rejected trial points): full band without them
            raw = {"whole": w, "isolated": vi, "matrix": vm}
            cleaned = True
            c = checks["clean"]
            w, vi, vm = c.get("whole", w), c.get("isolated", vi), c.get("board", vm)
        d_iso, d_mat = _pct(vi, w), _pct(vm, w)
        v = verdict(d_mat if mat else d_iso)
        note = None
        nets, elems = (reads or {}).get(name, (set(), set()))
        fixed = True  # the verdict is set by what is missing, not by Δ
        # N/A only when the row cannot be judged by design; a value nobody got is a FAIL (SIM-04, RT-07).
        if w is None:
            v = "FAIL"
            note = "failed in the whole design" + (f" ({wfail[name]})" if wfail and name in wfail else "") + \
                ", so it cannot be checked: fix the .meas line"
        elif elems & shared:
            v, note = "N/A", "reads a source or supply shared with other Sub-CCTs: a whole-design quantity"
        elif nets and nets <= driven:
            v, note = "N/A", "reads only inputs replayed into this Sub-CCT"
        elif "matrix" in modes and mat is None:
            v, note = "FAIL", "the board run did not finish, so there is no board value"
        elif mat is not None and vm is None:
            v = "FAIL"
            note = "ran in the whole design, no value on the board" + \
                (f" ({mat['errors'][name]})" if name in mat.get("errors", {}) else "")
        elif not mat and iso is not None and vi is None:
            v = "FAIL"
            note = "ran in the whole design, no value in the isolated run" + \
                (f" ({iso['errors'][name]})" if name in iso.get("errors", {}) else "")
        else:
            fixed = False
        row = {"id": f"meas:{name}", "label": name, "kind": "meas", "whole": w, "isolated": vi,
               "matrix": vm, "iso_delta_pct": d_iso, "delta_pct": d_mat, "verdict": v}
        if raw is not None:
            row["raw"] = raw
            row["band"] = wb["band"] if wb is not None and wb.get("value") is not None else None  # type: ignore[index]
        if unbanded:
            extra = "full band: a Sub-CCT run has no waveform for the band filter"
            note = f"{note}; {extra}" if note else extra
        if checks["clean"]:
            n = sum(checks["dropped"].values())
            extra = (f"{n} zero-length solver row{'s' if n != 1 else ''} left out of the full-band value "
                     f"({', '.join(checks['dropped'])})")
            note = f"{note}; {extra}" if note else extra
        if checks["spike"] and v != "N/A":
            row["spike"] = checks["spike"]
            extra = spike_note(checks["spike"], row.get("band"))
            note = f"{note}; {extra}" if note else extra
        partly = sorted({who for n in nets for who in ideal_nets.get(n, [])} | {e for e in elems if e in ideal_parts})
        if not fixed:
            cd = None
            if corner_res and mat is not None:
                row["corners"] = {}
                cd = {}
                for cname, cr in corner_res.items():
                    cv = _corner_value(cr, name, banded, cleaned)
                    cd[cname] = _pct(cv, w)
                    row["corners"][cname] = {"value": cv, "delta_pct": cd[cname]}
            f_hi = (row.get("band") or {}).get("f_hi")
            sp = checks["spike"]
            judge(row, d_mat if mat else d_iso, cd, sp,
                  spike_removed=sp is not None and f_hi is not None and float(f_hi) <= float(sp["limit_hz"]),
                  idealised=bool(partly))
        if partly and v != "N/A":
            extra = "partly simulated: " + "; ".join(partly[:3]) + (" …" if len(partly) > 3 else "")
            note = f"{note}; {extra}" if note else extra
        if note:
            row["note"] = note
        out["rows"].append(row)
    for p in sc.ports:
        if p["direction"] != "observe" or p["kind"] not in ("signal", "power"):
            continue
        net = p["net"]
        w = _wave(caps.get(whole.drive_vec.get(net, "")))
        if w is None:
            continue
        row = {"id": f"port:{net}", "label": f"v({net}) waveform", "kind": "port", "unit": "V", "whole": _mean(w),
               "isolated": None, "matrix": None, "iso_delta_pct": None, "delta_pct": None}
        for mode, key, dkey in (("ideal", "isolated", "iso_delta_pct"), ("matrix", "matrix", "delta_pct")):
            r = results.get(mode)
            g = _wave(r["caps"].get(r["probes"].get(net, ""))) if r else None
            if g is not None:
                err, mean = _compare(w, g)
                row[key], row[dkey] = mean, err
        row["verdict"] = verdict(row["delta_pct"] if mat else row["iso_delta_pct"])
        row["note"] = "mean shown; Δ is the RMS error of the waveform, % of its swing (or of its level when larger)"
        if "matrix" in modes and mat is None:  # no board value: the isolated Δ alone must not pass it
            row["verdict"] = "FAIL"
            row["note"] = "the board run did not finish, so there is no board waveform"
        else:
            cd = None
            if corner_res and mat is not None:
                row["corners"] = {}
                cd = {}
                for cname, cr in corner_res.items():
                    g = _wave(cr["caps"].get(cr["probes"].get(net, "")))
                    err, mean = _compare(w, g) if g is not None else (None, None)
                    cd[cname] = err
                    row["corners"][cname] = {"value": mean, "delta_pct": err}
            judge(row, row["delta_pct"] if mat else row["iso_delta_pct"], cd)
        out["rows"].append(row)
    # A run that was asked for and did not finish is a FAIL row of its own, so the scorecard never
    # reads as a pass (or as "every metric within" the band) when nothing was measured.
    for mode in modes:
        if mode in results:
            continue
        err = str(out["runs"].get(mode, {}).get("error") or "it did not run").strip().splitlines()[0]
        out["rows"].append({"id": f"run:{mode}", "label": RUN_LABELS.get(mode, f"{mode} run"), "kind": "run",
                            "whole": None, "isolated": None, "matrix": None, "iso_delta_pct": None, "delta_pct": None,
                            "verdict": "FAIL", "note": f"The {RUN_LABELS.get(mode, mode).lower()} failed: {err[:400]}"})
    if mat is not None and getattr(mat["deck"], "stress", None):
        srows, worst = switch_stress(mat["deck"].stress, mat["meas"])
        out["rows"].extend(srows)
        if worst:
            out["switch_current"] = worst
    if not out["rows"]:
        out["notes"].append("Nothing to compare: no .meas of the design reads only this Sub-CCT and it hands on no waveform.")
    if results:
        _overall(out, out["rows"])
    else:
        out["verdict"] = "FAIL"
    if not results:
        out["notes"].append("No Sub-CCT run finished.")
    return out
