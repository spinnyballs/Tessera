"""Recombine the Sub-CCTs into the whole design, each on its own routed board (ADR-002 §8, issue #48).

Stage 5 checks each Sub-CCT alone, open loop. Recombination closes the loops again: every Sub-CCT's
``matrix`` deck (its parts on the routed, back-annotated board, its own bench rails and
instruments) becomes one subcircuit, and the subcircuits are wired together at their boundary
ports, the way the boards would be cabled together. The result predicts the whole design as built
from board-sized pieces, including feedback across cuts, and is scored against the whole design
with the design's own ``.meas`` lines.

The models swapped in are the Sub-CCT netlists themselves, not reduced behavioural models: they
keep every nonlinearity and need no fitting. A Sub-CCT that does not fit the board is left out and
the recombination is not run.

Port wiring: a driven port connects at the node its replay source would drive (the AWG tap in
matrix mode, without the AWG's 50 Ohm, since a cable replaces the AWG), an observed port at its
probe node (the scope tap). Buses and simulation-only data links connect at their net node. A
stray coupling capacitor that every Sub-CCT it touches carried (its far end replayed through a
coupling port) stays on one board, wired to the net it couples into; that net is not a cable.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from .band_filter import BandSettings, row_checks, spike_note
from .deck_runner import CancelFlag, DeckRejected, DeckRunError, check_cancel, run_deck
from .design_ir import _VEC_IN_EXPR, _wrap
from .design_map import DesignMap
from .partitioner import Partition
from .spec import BoardSpec
from .subcct_deck import build_subcct_deck
from .subcct_eval import PASS_PCT, WARN_PCT, _overall, _pct, coupled_rails, verdict
from .uncertainty import decide, deck_reltol, decision_rule, row_budget, switch_spread

__all__ = ["RecombinedDeck", "build_recombined_deck", "recombine"]

_ANALYSES = (".tran", ".ac", ".dc", ".op", ".noise", ".tf", ".sens", ".pz", ".disto")
_BND = re.compile(r"^(V_BND_|R_BND_)", re.I)


@dataclass
class RecombinedDeck:
    text: str
    #: Sub-CCT index -> {design net: node of the subcircuit port}
    ports: Dict[int, Dict[str, str]] = field(default_factory=dict)
    meas: List[str] = field(default_factory=list)
    dropped: List[str] = field(default_factory=list)
    nets: List[str] = field(default_factory=list)  # top-level boundary nets
    deduped: Dict[int, List[str]] = field(default_factory=dict)  # shared sources left to another board
    #: nets wired only so a stray coupling capacitor sees both its ends (simulation only, no cable)
    coupling: List[str] = field(default_factory=list)
    #: matrix mode: switch models on every Sub-CCT's routed paths, and whether any board is calibrated
    switch_models: List[str] = field(default_factory=list)
    calibrated: bool = False


def _tokens(lines: Sequence[str]) -> Set[str]:
    out: Set[str] = set()
    for ln in lines:
        if ln.startswith(("*", ".")):
            continue
        out.update(t.lower() for t in ln.split()[1:])
    return out


def _elements(lines: Sequence[str]) -> Set[str]:
    depth = 0
    out: Set[str] = set()
    for ln in lines:
        low = ln.strip().lower()
        if low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth -= 1
        elif depth == 0 and low and not low.startswith(("*", ".", "+")):
            out.add(low.split()[0])
    return out


def _shared_supply_plan(dmap: DesignMap, part: Partition) -> Tuple[Dict[int, Set[str]], Dict[int, Set[str]], List[str]]:
    """Rails that feed parts of several Sub-CCTs are cabled between the boards, so the sources and
    supply networks every Sub-CCT carried a copy of (the 24 V bench model, a rail source) stay on
    one board only. Returns (parts to leave out per Sub-CCT, rails no bench rail holds per Sub-CCT,
    cabled rails)."""
    cabled = sorted(coupled_rails(dmap, part))
    if not cabled:
        return {}, {}, []
    holders: Dict[str, List[int]] = {}
    for sc in part.subccts:
        for r in sc.attached:
            holders.setdefault(r, []).append(sc.index)
    shared = {r for r, gs in holders.items() if len(gs) > 1}
    touch: Dict[str, Set[str]] = {}
    for p in dmap.parts:
        for nd in p.nodes:
            net = dmap.node_net.get(nd)
            if net is not None:
                touch.setdefault(net, set()).add(p.ref)
    connected = set(cabled) | {p["net"] for sc in part.subccts for p in sc.ports}
    exclude: Dict[int, Set[str]] = {sc.index: set() for sc in part.subccts}
    members = {sc.index: set(sc.refs) | set(sc.attached) for sc in part.subccts}
    host_of = {p.ref: p.reason.split(" of ", 1)[1] for p in dmap.parts
               if p.cls == "PARASITIC" and p.reason.startswith(("ESR of ", "DCR of "))}
    host_of = {r: h for r, h in host_of.items() if any(h in m for m in members.values())}
    for r in sorted(shared):
        p = dmap.part(r)
        if p is None or r in host_of:
            continue
        nets = {dmap.node_net[nd] for nd in p.nodes if nd in dmap.node_net}
        if all(n in connected or dmap.nets[n].kind == "ground" or touch.get(n, set()) <= shared for n in nets):
            for g in holders[r][1:]:
                exclude[g].add(r)
    # An ESR or DCR is part of one capacitor or inductor: it stays on every board that carries that
    # part and on no other, whichever Sub-CCT happens to come first.
    for r, host in host_of.items():
        for g, m in members.items():
            if r in m and (host not in m or host in exclude[g]):
                exclude[g].add(r)
    no_bench: Dict[int, Set[str]] = {sc.index: set() for sc in part.subccts}
    for net in cabled:
        feeders = []
        for sc in part.subccts:
            mem = (set(sc.refs) | set(sc.attached)) - exclude[sc.index]
            for r in mem:
                p = dmap.part(r)
                if p is None:
                    continue
                for i, nd in enumerate(p.nodes):
                    if dmap.node_net.get(nd) != net:
                        continue
                    if p.cls in ("SOURCE", "SUPPLY", "SIM_ONLY") or (i < len(p.directions) and p.directions[i] == "out"):
                        feeders.append(sc.index)
        keep = None if feeders else min(sc.index for sc in part.subccts)
        for sc in part.subccts:
            if sc.index != keep:
                no_bench[sc.index].add(net)
    return exclude, no_bench, cabled


def build_recombined_deck(dmap: DesignMap, spec: BoardSpec, part: Partition, *,
                          analyses: Optional[Sequence[str]] = None, mode: str = "matrix") -> RecombinedDeck:
    """The whole design as Sub-CCT subcircuits on their boards, wired at the boundary ports."""
    unfit = [sc.name for sc in part.subccts if not sc.fits]
    if unfit:
        raise ValueError(f"{', '.join(unfit)} do(es) not fit the board, so the design cannot be recombined.")
    rec = RecombinedDeck(text="")
    defs: List[str] = []
    blocks: List[str] = []
    top: List[str] = []
    nodes_in: Dict[int, Set[str]] = {}
    elems_in: Dict[int, Set[str]] = {}
    boundary: Set[str] = set()
    exclude, no_bench, cabled = _shared_supply_plan(dmap, part)
    # a stray coupling capacitor goes to every Sub-CCT it touches, its far end replayed through a
    # coupling port: once the boards are wired together one copy is enough
    for m in sorted({p["model"] for sc in part.subccts for p in sc.ports if p["kind"] == "coupling"}):
        for g in [sc.index for sc in part.subccts if m in sc.attached][1:]:
            exclude.setdefault(g, set()).add(m)
    rec.deduped = {k: sorted(v) for k, v in exclude.items() if v}
    for sc in part.subccts:
        deck = build_subcct_deck(dmap, spec, sc, mode=mode, keep_meas=False, analyses=[],
                                 exclude=exclude.get(sc.index, ()), no_bench_rails=no_bench.get(sc.index, ()))
        rec.switch_models = sorted(set(rec.switch_models) | set(deck.switch_models))
        rec.calibrated = rec.calibrated or deck.calibrated
        if not defs:
            defs = list(deck.defs)
        at: Dict[str, str] = {}
        gone = {p["net"] for p in sc.ports if p["kind"] == "coupling" and p.get("model") in exclude.get(sc.index, ())}
        for src in deck.sources:
            if src.get("kind") != "rail" and src["net"] not in gone:
                at[src["net"]] = src["node"]
        for p in sc.ports:
            net = p["net"]
            if net in gone:
                continue
            if p["direction"] == "observe":
                at[net] = deck.probe.get(net, net)
            elif p["direction"] == "bidir" or net not in at:
                at.setdefault(net, deck.probe.get(net, net))
        # the replay source goes; a cable from the other board drives the port instead
        body = [ln for ln in deck.body if not _BND.match(ln)]
        # supply rails shared by several boards are cabled together (one bench supply for the stack)
        toks0 = _tokens(deck.body)
        for net in cabled:
            if net not in at and net in toks0:
                at[net] = net
        # outputs of an off-board model that lives here and is replayed into other Sub-CCTs (a tach),
        # and nets replayed into another Sub-CCT for a coupling capacitor that lives there
        toks = _tokens(body)
        for other in part.subccts:
            for p in other.ports:
                if p.get("model") and sc.index in p.get("from", []) and p["net"] not in at and p["net"] in toks:
                    if p["kind"] == "coupling" and p["model"] in exclude.get(other.index, ()):
                        continue
                    at[p["net"]] = p["net"]
        port_nodes = list(dict.fromkeys(at.values()))
        if "0" in port_nodes:
            port_nodes.remove("0")
        nets_of_node: Dict[str, str] = {}
        for net, node in at.items():
            nets_of_node.setdefault(node, net)
        name = f"tessera_subcct_s{sc.index}"
        blocks.append(f"* ---- {sc.name}: {len(sc.refs)} parts on its own board")
        blocks.append(f".subckt {name} {' '.join(port_nodes)}".rstrip())
        blocks.extend(body)
        blocks.append(f".ends {name}")
        top.append(f"X_S{sc.index} {' '.join(nets_of_node[n] for n in port_nodes)} {name}".replace("  ", " "))
        rec.ports[sc.index] = {nets_of_node[n]: n for n in port_nodes}
        boundary.update(nets_of_node[n] for n in port_nodes)
        nodes_in[sc.index] = _tokens(body)
        elems_in[sc.index] = _elements(body)
    coupled = {p["net"] for sc in part.subccts for p in sc.ports if p["kind"] == "coupling"} - set(cabled) - {
        p["net"] for sc in part.subccts for p in sc.ports if p["kind"] != "coupling"}
    rec.nets = sorted(boundary - coupled)
    rec.coupling = sorted(boundary & coupled)

    owner: Dict[str, int] = {}
    for sc in part.subccts:
        for r in sc.refs:
            owner.setdefault(r.lower(), sc.index)
    for sc in part.subccts:
        for r in sc.attached:
            owner.setdefault(r.lower(), sc.index)

    def where(node: str) -> Optional[str]:
        node = node.lower()
        net = dmap.node_net.get(node)
        if net is not None and net in boundary:
            return net
        if net is not None and dmap.nets.get(net) is not None and dmap.nets[net].kind == "ground":
            return "0"
        cands = [c for c in ((net or node), node) if c]
        # the Sub-CCT whose own parts touch the node, then any that has it
        by_part = sorted({owner[lf.ref.lower()] for lf in dmap.flat.leaves
                          if node in lf.nodes and lf.ref.lower() in owner})
        for k in by_part + sorted(nodes_in):
            for c in cands:
                if c in nodes_in[k]:
                    return f"x_s{k}.{c}"
        # a node inside a part kept as a subcircuit (an MCU model's internal t_c)
        if "." in node:
            head = node.split(".")[0]
            for k in sorted(elems_in):
                if head in elems_in[k]:
                    return f"x_s{k}.{node}"
        return None

    directives: List[str] = []
    for d in dmap.design.directives:
        kw = d.keyword
        if kw in (".end", ".save", ".probe", ".print", ".plot", ".ic", ".nodeset"):
            continue
        if analyses is not None and kw in _ANALYSES:
            continue
        if kw not in (".meas", ".measure"):
            directives.append(d.text)
            continue
        ok = True

        def rep(m: "re.Match[str]") -> str:
            nonlocal ok
            fn, a, b = m.group(1), m.group(2), m.group(3)
            if fn.lower() == "i":
                # The element now lives inside X_S<k>: ngspice names its branch current
                # <letter>.<instance path>.<name>, e.g. i(L1) -> i(l.x_s1.l1), i(XB.L1) -> i(l.x_s1.xb.l1).
                el = a.lower()
                path = el.split(".")
                k = owner.get(el)
                ks = [k] if k is not None else []
                ks += [j for j in sorted(elems_in) if j not in ks]
                for j in ks:
                    if el in elems_in[j] or (len(path) > 1 and path[0] in elems_in[j]):
                        return f"i({path[-1][0]}.x_s{j}.{el})"
                ok = False
                return m.group(0)
            na = where(a)
            nb = where(b) if b else None
            if na is None or (b and nb is None):
                ok = False
                return m.group(0)
            return f"{fn}({na},{nb})" if b else f"{fn}({na})"

        text = _VEC_IN_EXPR.sub(rep, d.text)
        toks = d.text.split()
        mname = toks[2].lower() if len(toks) > 2 else "?"
        if ok:
            directives.append(text)
            rec.meas.append(mname)
        else:
            rec.dropped.append(f".meas {mname}: reads a node or current no Sub-CCT keeps")
    directives = list(analyses or []) + directives

    title = dmap.design.title.lstrip("* ").strip() or "design"
    out = [f"* {title}: recombined from {len(part.subccts)} Sub-CCTs on their boards (Tessera stage 6)"]
    out += defs + blocks + ["* ---- boards wired at their boundary ports"] + top + directives + [".end"]
    rec.text = "\n".join(_wrap(ln) for ln in out) + "\n"
    return rec


def recombine(dmap: DesignMap, spec: BoardSpec, part: Partition, *,
              whole_measurements: Optional[Dict[str, Optional[float]]] = None,
              analyses: Optional[Sequence[str]] = None, timeout_s: Optional[float] = None,
              mode: str = "matrix", progress: Optional[Callable[[str, int, int], None]] = None,
              cancel: Optional[CancelFlag] = None, band: Optional[object] = None,
              whole_band: Optional[Dict[str, dict]] = None) -> dict:
    """Run the recombined design and score every ``.meas`` it keeps against the whole design.

    ``progress(label, done, total)`` and ``cancel`` work as in ``evaluate_partition``.
    ``band``: score PP/RMS rows through a band filter, as in ``evaluate_partition``; ``whole_band``
    goes with ``whole_measurements`` (the Δ audit's ``whole.band_measurements`` for the same band).
    """
    t0 = time.perf_counter()
    rec = build_recombined_deck(dmap, spec, part, analyses=analyses, mode=mode)
    bs: Optional[BandSettings] = band if isinstance(band, BandSettings) else BandSettings.from_dict(band)  # type: ignore[arg-type]
    if not bs.active:
        bs = None
    whole = whole_measurements if (bs is None or whole_band is not None) else None
    wband: Dict[str, dict] = dict(whole_band or {})
    whole_s = None
    wfail: Dict[str, str] = {}
    total = 1 if whole is not None else 2
    say = progress or (lambda _l, _d, _t: None)
    if whole is None:
        check_cancel(cancel)
        say("whole design", 0, total)
        text = dmap.design.to_spice() if analyses is None else _with_analyses(dmap, analyses)
        wres = run_deck("whole.cir", {"whole.cir": text}, timeout_s=timeout_s, cancel=cancel, internal=True,
                        band=bs)
        whole, whole_s = dict(wres["measurements"]), wres["elapsed_s"]  # type: ignore[arg-type]
        wband = dict(wres.get("band_measurements", {}))  # type: ignore[arg-type]
        wfail = dict(wres.get("meas_errors", {}))  # type: ignore[arg-type]
    solver_note = None
    check_cancel(cancel)
    say("recombined design", total - 1, total)
    try:
        res = run_deck("recombined.cir", {"recombined.cir": rec.text}, timeout_s=timeout_s, cancel=cancel, internal=True,
                           band=bs)
    except DeckRunError as e:
        if "breakpoint in the past" not in str(e):
            raise DeckRunError(f"The recombined design did not run: {e}") from e
        # ngspice-42 can abort right after the operating point with "breakpoint in the past" on a
        # large stitched deck; a tighter truncation-error factor gets it through (the dual-fan split
        # with project tiles hits this; the same deck runs in ideal mode)
        text = rec.text.replace("\n.end\n", "\n.options trtol=1\n.end\n")
        try:
            say("recombined design (retry, trtol=1)", total - 1, total)
            res = run_deck("recombined.cir", {"recombined.cir": text}, timeout_s=timeout_s, cancel=cancel, internal=True,
                           band=bs)
        except (DeckRejected, DeckRunError) as e2:
            raise DeckRunError(f"The recombined design did not run: {e2}") from e2
        solver_note = "ngspice stopped with 'breakpoint in the past'; ran again with .options trtol=1"
    except DeckRejected as e:
        raise DeckRunError(f"The recombined design did not run: {e}") from e
    say("done", total, total)
    got: Dict[str, Optional[float]] = dict(res["measurements"])  # type: ignore[arg-type]
    rerr: Dict[str, str] = dict(res.get("meas_errors", {}))  # type: ignore[arg-type]
    rband: Dict[str, dict] = dict(res.get("band_measurements", {}))  # type: ignore[arg-type]
    rows = []
    board = mode == "matrix"
    spread = switch_spread(rec.switch_models, calibrated=rec.calibrated) if board else None
    reltol = deck_reltol(rec.text, dmap.design.to_spice())
    for name in rec.meas:
        w, r = whole.get(name), got.get(name)
        raw = None
        wb = wband.get(name)
        if bs is not None and wb is not None and wb.get("value") is not None:
            raw = {"whole": w, "recombined": r}
            w, r = wb["value"], (rband.get(name) or {}).get("value")
            if r is None and raw["recombined"] is not None:  # no waveform: ngspice's values, not half banded
                w, r = raw["whole"], raw["recombined"]
                raw = None
        checks = row_checks(name, {"whole": wband, "recombined": rband})
        if raw is None and checks["clean"]:
            # ngspice wrote rows at one instant (rejected trial points): full band without them
            raw = {"whole": w, "recombined": r}
            w, r = checks["clean"].get("whole", w), checks["clean"].get("recombined", r)
        d = _pct(r, w)
        row = {"id": f"meas:{name}", "label": name, "whole": w, "recombined": r, "delta_pct": d,
               "verdict": verdict(d)}
        notes = []
        if raw is not None:
            row["raw"] = raw
            row["band"] = wb["band"] if bs is not None and wb is not None and wb.get("value") is not None else None  # type: ignore[index]
        if checks["clean"]:
            n = sum(checks["dropped"].values())
            notes.append(f"{n} zero-length solver row{'s' if n != 1 else ''} left out of the full-band value "
                         f"({', '.join(checks['dropped'])})")
        if checks["spike"]:
            row["spike"] = checks["spike"]
            notes.append(spike_note(checks["spike"], row.get("band")))
        if notes:
            row["note"] = "; ".join(notes)
        # Uncertainty and the decision rule (ADR-005). Nothing is cut here, so no cut term: the whole
        # Δ is what the boards add, scaled over the switch range.
        sp = checks["spike"]
        f_hi = (row.get("band") or {}).get("f_hi")
        budget = row_budget(d, board=board, cut=False, spread=spread, reltol=reltol, spike=sp,
                            spike_removed=sp is not None and f_hi is not None and float(f_hi) <= float(sp["limit_hz"]),
                            whole=w)
        if budget is not None:
            row["uncertainty"] = budget
            row["nominal_verdict"] = row["verdict"]
            row["verdict"], rng = decide(d, budget["U_pct"], PASS_PCT, WARN_PCT)
            if rng:
                row["verdict_range"] = rng
        # A measurement nobody got a number for is not a pass (audit SIM-04, RT-07).
        if w is None:
            row["verdict"] = "FAIL"
            row["note"] = "failed in the whole design" + (f" ({wfail[name]})" if name in wfail else "") + \
                ", so it cannot be checked"
        elif r is None:
            row["verdict"] = "FAIL"
            row["note"] = "ran in the whole design, no value in the recombined design" + \
                (f" ({rerr[name]})" if name in rerr else "")
        rows.append(row)
    out = {
        "format": "tessera.recombination", "version": 1, "profile": part.profile, "mode": mode,
        "subccts": [sc.index for sc in part.subccts], "boundary_nets": rec.nets,
        "coupling_nets": rec.coupling, "ports": {str(k): v for k, v in rec.ports.items()},
        "rows": rows, "dropped": rec.dropped, "band": bs.to_dict() if bs else None,
        "decision_rule": decision_rule(PASS_PCT, WARN_PCT),
        "uncertainty": {"switch": spread, "reltol": reltol},
        "analyses": list(analyses) if analyses is not None else [d.text for d in dmap.design.directives if d.keyword in _ANALYSES],
        "elapsed_s": round(time.perf_counter() - t0, 2), "recombined_s": res["elapsed_s"], "whole_s": whole_s,
        "deck_lines": rec.text.count("\n"), "solver_note": solver_note,
    }
    _overall(out, rows)
    return out


def _with_analyses(dmap: DesignMap, analyses: Sequence[str]) -> str:
    from .design_ir import Directive

    ds = [Directive(keyword=a.split()[0].lower(), text=a) for a in analyses]
    ds += [d for d in dmap.design.directives if d.keyword not in _ANALYSES]
    return dmap.design.to_spice(directives=ds)

