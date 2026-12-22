"""Waveform relaxation across Sub-CCT cuts: the experiment behind README.md in this folder.

    python waveform_relaxation.py deck dual_fan --profile tessera-24 --order 2,1 --open vin24
    python waveform_relaxation.py deck dual_fan --profile tessera-24 --order 2,1 --load current --tstop 4m
    python waveform_relaxation.py deck filter_chain --profile rev1 --jacobi
    python waveform_relaxation.py chain 8 --jacobi --sweeps 8
    python waveform_relaxation.py ladder

Stage 5 replays every cut signal from the whole-design run once. Here the replay is repeated: each net
that crosses a cut has one owner, the Sub-CCT that drives it. The owner is loaded with the current its
readers drew in their last run, the readers are driven with the voltage the owner produced in its last
run, and the runs repeat. Supply rails that feed several Sub-CCTs close the same way, except the ones named
with ``--open``, which stay replayed from the whole run. The fixed point is the design that Recombine
simulates in one run, so every sweep is compared with that run.

An experiment, not product code: Studio does not import it.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

REPO = Path(__file__).resolve().parents[3]
BENCH = REPO / "virtual-bench"
FIXTURES = BENCH / "tests" / "fixtures"
for p in (BENCH, BENCH / "tests"):
    sys.path.insert(0, str(p))

from dual_fan_ref import DUAL_FAN, overrides_for  # noqa: E402
from stress_harness import gain_chain  # noqa: E402
from virtual_bench.band_filter import BandSettings  # noqa: E402
from virtual_bench.deck_runner import compress_pwl, run_deck  # noqa: E402
from virtual_bench.design_ir import Directive, parse_spice_design  # noqa: E402
from virtual_bench.design_map import map_design  # noqa: E402
from virtual_bench.partitioner import partition_design  # noqa: E402
from virtual_bench.recombine import _shared_supply_plan, build_recombined_deck  # noqa: E402
from virtual_bench.spec import build_board_spec  # noqa: E402
from virtual_bench.subcct_deck import build_subcct_deck  # noqa: E402
from virtual_bench.subcct_eval import (  # noqa: E402
    CAPTURE_TOL, _compare, _cumtrapz, _ideal_source_on, _load_lines, _meas_reads, _produces, _pwl, _wave, build_whole_deck,
    coupled_rails, replay_options,
)

BAND = BandSettings.from_dict({"default": "scope_20mhz"})  # Studio's default for new designs
Wave = Tuple[np.ndarray, np.ndarray]
SLOT = 2e-6  # s: a power net's current is averaged over slots this long (see charge_to_current)


def simulate(name: str, text: str, vectors: Sequence[str]) -> dict:
    caps = list(dict.fromkeys(vectors))
    return run_deck(name, {name: text}, capture=caps, signals=caps[:1] or None, capture_tol=CAPTURE_TOL,
                    timeout_s=3000, internal=True, band=BAND)


def value(res: dict, name: str) -> Optional[float]:
    """A row as Studio scores it: through the band when it has a banded value, else ngspice's own."""
    b = (res.get("band_measurements") or {}).get(name) or {}
    return b["value"] if b.get("value") is not None else res["measurements"].get(name)


def pct(got: Optional[float], ref: Optional[float]) -> float:
    return math.nan if got is None or ref is None else (got - ref) / max(abs(ref), 1e-9) * 100.0


def change(old: Wave, new: Wave) -> float:
    """How far a waveform moved in one sweep: NRMSE in %, the measure stage 5 scores waveforms with."""
    if len(old[0]) == 1:
        old = (new[0], np.full_like(new[0], old[1][0]))
    return _compare(old, new)[0]


def charge_to_current(q: Wave) -> Wave:
    """The current a replayed supply delivers, from its integral, averaged over ``SLOT``.

    The current itself is useless on a net with bypass capacitors: they differentiate the replay's
    straight-line segments into spikes (up to 190 A on the dual-fan's 24 V input, whose mean is a few tens of mA)."""
    t = np.arange(q[0][0], q[0][-1] + SLOT / 2, SLOT)
    i = np.diff(np.interp(t, *q)) / SLOT
    return np.concatenate(([t[0]], (t[1:] + t[:-1]) / 2, [t[-1]])), np.concatenate((i[:1], i, i[-1:]))


def conductance_load(name: str, node: str, volts: Wave, amps: List[Wave]) -> List[str]:
    """The readers' draw as a time-varying conductance I/V. Unlike a replayed current it stops drawing when
    the net is not up yet, so it cannot pull a rail below zero while its regulator is still starting."""
    t = amps[0][0]
    i, v = sum(np.interp(t, *a) for a in amps), np.interp(t, *volts)
    g = np.where(v > 0.05, np.clip(i / np.maximum(v, 0.05), 0.0, 20.0), 0.0)
    back = np.minimum(i, 0.0)  # current the readers push back stays a current
    lines = [f"V_LG_{name} lg_{name} 0 {_pwl(*compress_pwl(t, g, 1e-4 * np.ptp(g) + 1e-12))}",
             f"B_LG_{name} {node} 0 I=v(lg_{name})*v({node})"]
    if np.ptp(back) > 1e-4 * np.ptp(i):
        lines.append(f"I_LR_{name} {node} 0 {_pwl(*compress_pwl(t, back, 1e-4 * np.ptp(i)))}")
    return lines


def signal_load(net: str, volts: Wave, amps: List[Wave]) -> List[str]:
    """Stage 5's R/C + bias fit. When it is poor, once more without the first quarter of the run (a pull-up to a
    rail that is still rising is not an R plus a constant bias), then also with the current averaged over
    ``SLOT`` (the capacitor spikes at the replay's edges hide the rest)."""
    lines, desc = _load_lines(net, volts, amps, "signal")
    if desc["model"] != "current":
        return lines
    averaged = [charge_to_current((a[0], _cumtrapz(*a))) for a in amps]
    for tries in (amps, averaged):
        t = np.unique(np.concatenate([volts[0]] + [a[0] for a in tries]))
        t = t[t > t[-1] / 4]
        again, desc = _load_lines(net, (t, np.interp(t, *volts)), [(t, np.interp(t, *a)) for a in tries], "signal")
        if desc["model"] == "rc":
            return again
    return lines


def load_design(name: str, profile: str):
    path = next(p for p in (DUAL_FAN if name == "dual_fan" else FIXTURES / f"{name}.cir",
                            FIXTURES / "golden" / f"{name}.cir") if p.exists())
    return split(path.name, path.read_text(encoding="utf-8"), profile, overrides_for(path), loop_local=name != "two_stage_buck")


def split(name: str, text: str, profile: str, overrides: Optional[dict] = None, *, loop_local: bool = True):
    files = {name: text}
    for lib in (FIXTURES / "golden" / "golden_models.lib", FIXTURES / "opamp_macro.lib"):
        if lib.name in text:
            files[lib.name] = lib.read_text(encoding="utf-8")
    dmap = map_design(parse_spice_design(name, files), overrides=overrides or {})
    spec = build_board_spec(profile)
    return dmap, spec, partition_design(dmap, spec, loop_local=loop_local)


class Relaxation:
    def __init__(self, dmap, spec, part, *, mode: str = "matrix", load: str = "conductance", open_nets: Sequence[str] = ()):
        self.dmap, self.spec, self.part, self.mode, self.load = dmap, spec, part, mode, load
        members = {sc.index: set(sc.refs) | set(sc.attached) for sc in part.subccts}
        self.owner: Dict[str, int] = {}
        self.readers: Dict[str, List[Tuple[int, str]]] = {}
        for sc in part.subccts:
            for p in sc.ports:
                if p["direction"] == "drive" and p.get("from"):
                    self.owner[p["net"]] = p["from"][0]
                    self.readers.setdefault(p["net"], []).append((sc.index, p["kind"]))
        held = set()  # rails every Sub-CCT holds with the design's own ideal source: nothing to exchange
        for net, groups in coupled_rails(dmap, part).items():
            if all(_ideal_source_on(dmap, members[g], net) for g in groups):
                held.add(net)
                continue
            if net in open_nets:  # replayed from the whole run into every Sub-CCT, as stage 5 does
                self.owner[net], self.readers[net] = 0, [(g, "rail") for g in groups]
                continue
            makes = [g for g in groups if _produces(dmap, members[g], net) or _ideal_source_on(dmap, members[g], net)]
            own = makes[0] if makes else min(groups)
            self.owner[net] = own
            self.readers[net] = [(g, "rail") for g in groups if g != own]
        # one bench supply for the stack, as in Recombine
        exclude, no_bench, _ = _shared_supply_plan(dmap, part)

        def on_held(ref: str) -> bool:
            p = dmap.part(ref)
            return p is not None and bool({dmap.node_net.get(n) for n in p.nodes} & held)

        # a stray coupling capacitor stays on both boards: its far end is replayed
        coupling = {p["model"] for sc in part.subccts for p in sc.ports if p["kind"] == "coupling"}
        self.exclude = {g: {r for r in refs if not on_held(r) and r not in coupling} for g, refs in exclude.items()}
        self.no_bench = {g: set(nets) - held for g, nets in no_bench.items()}
        self.volts: Dict[str, Wave] = {}
        self.amps: Dict[str, Dict[int, Wave]] = {}  # net -> reader -> current it draws
        self.first_amps: Dict[str, List[Wave]] = {}  # from the whole run, until the readers have run
        self.last: Dict[int, tuple] = {}
        self._cable: Dict[int, Dict[str, str]] = {}
        self.seconds = 0.0

    def start(self, whole, res: Optional[dict]) -> None:
        """From the whole-design run (as stage 5), or cold: rails at their nominal voltage, signals at 0 V."""
        for net in self.owner:
            n = self.dmap.nets.get(net)
            dc = abs(n.voltage) if n is not None and n.voltage is not None and n.kind in ("rail", "power") else 0.0
            self.volts[net] = (np.array([0.0]), np.array([float(dc)]))
            if res is not None:
                self.volts[net] = _wave(res["captures"][whole.drive_vec[net]])
        if res is not None:
            for (g, net), vecs in whole.load_vecs.items():
                if self.owner.get(net) == g:
                    self.first_amps[net] = [_wave(res["captures"][v]) for v in vecs]

    def is_power(self, net: str) -> bool:
        return any(k in ("rail", "power") for _g, k in self.readers[net])

    def cable_node(self, sc, net: str) -> str:
        """Where a cable for ``net`` would plug into this board, as Recombine wires it."""
        if sc.index not in self._cable:
            deck = build_subcct_deck(self.dmap, self.spec, sc, mode=self.mode, analyses=[], keep_meas=False)
            self._cable[sc.index] = {p["net"]: deck.probe[p["net"]] for p in sc.ports if p["net"] in deck.probe}
        return self._cable[sc.index].get(net, net)

    def _deck(self, sc):
        stimuli, rails, extra, t_end = {}, {}, [], 0.0
        for net, own in self.owner.items():
            for g, kind in self.readers[net]:
                if g == sc.index:
                    (rails if kind == "rail" else stimuli)[net] = _pwl(*self.volts[net])
                    t_end = max(t_end, float(self.volts[net][0][-1]))
            amps = list(self.amps.get(net, {}).values()) or self.first_amps.get(net, [])
            # a coupling capacitor sits in both decks, so it already loads the owner
            if own != sc.index or not amps or all(kind == "coupling" for _g, kind in self.readers[net]):
                continue
            t_end = max(t_end, float(amps[0][0][-1]))
            name, node = _safe(net), self.cable_node(sc, net)
            if not self.is_power(net):
                lines = signal_load(net, self.volts[net], amps)
            elif self.load == "conductance" and self.amps.get(net):
                lines = conductance_load(name, node, self.volts[net], amps)
            else:
                lines, _ = _load_lines(net, self.volts[net], amps, "power")
            extra += [ln.replace("{node}", node).replace("{name}", name) for ln in lines]
        extra += replay_options(self.dmap.design.directives, t_end)
        deck = build_subcct_deck(self.dmap, self.spec, sc, mode=self.mode, stimuli=stimuli, rails=rails,
                                 exclude=self.exclude.get(sc.index, ()), no_bench_rails=self.no_bench.get(sc.index, ()),
                                 extra_lines=extra)
        # Recombine cables the boards directly, without the AWG's 50 Ohm
        return deck, re.sub(r"^(R_BND_\S+ \S+ \S+) 50$", r"\1 1m", deck.text, flags=re.M)

    def _run(self, sc) -> tuple:
        deck, text = self._deck(sc)
        vec: Dict[Tuple[str, str], str] = {}
        for net, own in self.owner.items():
            if own == sc.index:
                vec["v", net] = f"v({deck.probe.get(net, net).lower()})"
            for g, kind in self.readers[net]:
                src = ("V_RAIL_" if kind == "rail" else "V_BND_") + _safe(net)
                if g == sc.index and re.search(rf"^{src} ", text, re.M):
                    vec["i", net] = f"i({src.lower()})"
                    if self.is_power(net) and self.load == "conductance":
                        # 1 V = 1 C that left the supply. Without the .ic the operating point puts a DC current through
                        # 1e15 Ohm: the node starts at 1e9 V and the charge drowns in rounding.
                        q = f"tessera_q_{_safe(net).lower()}"
                        text = text.replace("\n.end\n", f"\nB{q} 0 {q} I=-{vec['i', net]}\nC{q} {q} 0 1\nR{q} {q} 0 1e15\n"
                                                         f".ic v({q})=0\n.end\n")
                        vec["q", net] = f"v({q})"
                        del vec["i", net]
        return sc.index, deck, simulate(f"s{sc.index}.cir", text, list(vec.values())), vec

    def _take(self, out: tuple, moved: Dict[str, float]) -> None:
        g, deck, res, vec = out
        self.last[g] = (deck, res)
        self.seconds += res["elapsed_s"]
        for (what, net), name in vec.items():
            w = _wave(res["captures"].get(name))
            if w is None:
                continue
            if what == "q":
                self.amps.setdefault(net, {})[g] = charge_to_current(w)
            elif what == "i":
                self.amps.setdefault(net, {})[g] = (w[0], -w[1])  # ngspice counts current into the + pin
            else:
                moved[net] = change(self.volts[net], w)
                self.volts[net] = w

    def sweep(self, order: Sequence[int], *, jacobi: bool = False) -> Dict[str, float]:
        """Run every Sub-CCT once. Gauss-Seidel uses each result at once, Jacobi after the sweep."""
        scs = {sc.index: sc for sc in self.part.subccts}
        moved: Dict[str, float] = {}
        if jacobi:
            with ThreadPoolExecutor(3) as pool:
                for out in list(pool.map(lambda g: self._run(scs[g]), order)):
                    self._take(out, moved)
        else:
            for g in order:
                self._take(self._run(scs[g]), moved)
        return moved

    def rows(self) -> Dict[str, Optional[float]]:
        """Each .meas from a Sub-CCT that makes what it reads (not one that only gets it replayed)."""
        reads = _meas_reads(self.dmap)
        out: Dict[str, Optional[float]] = {}
        for g, (deck, res) in sorted(self.last.items()):
            driven = {n for n, r in self.readers.items() if any(x == g for x, _k in r)}
            for name in deck.meas:
                nets, _elems = reads.get(name, (set(), set()))
                if name not in out and not (nets and nets <= driven) and value(res, name) is not None:
                    out[name] = value(res, name)
        return out


def _safe(net: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", net)


def relax(dmap, spec, part, args) -> None:
    if args.tstop:  # the first part of the run only: no .meas rows, compare the waveforms
        keep = [d for d in dmap.design.directives if d.keyword not in (".tran", ".meas", ".measure")]
        tran = next(d.text.split() for d in dmap.design.directives if d.keyword == ".tran")
        dmap.design.directives = keep + [Directive(keyword=".tran", text=" ".join([*tran[:2], args.tstop, *tran[3:]]))]
    whole = build_whole_deck(dmap, part)
    rec = build_recombined_deck(dmap, spec, part, mode=args.mode)
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(simulate, "whole.cir", whole.text, whole.captures())
        b = pool.submit(simulate, "recombined.cir", rec.text, [f"v({n})" for n in rec.nets])
        wres, rres = a.result(), b.result()
    x = Relaxation(dmap, spec, part, mode=args.mode, load=args.load, open_nets=args.open)
    x.start(whole, None if args.cold else wres)
    order = args.order or [sc.index for sc in part.subccts]
    print(f"{len(part.subccts)} Sub-CCTs, owners {x.owner}; whole {wres['elapsed_s']:.1f} s, recombined {rres['elapsed_s']:.1f} s")
    table = {}
    for k in range(1, args.sweeps + 1):
        moved = x.sweep(order, jacobi=args.jacobi)
        table[k] = x.rows()
        off = {n: change(_wave(rres["captures"][f"v({n})"]), x.volts[n]) for n in moved if f"v({n})" in rres["captures"]}
        print(f"sweep {k}: {x.seconds:.1f} s so far")
        print("   moved this sweep, %:    " + "  ".join(f"{n} {c:.3g}" for n, c in sorted(moved.items())))
        print("   off from recombined, %: " + "  ".join(f"{n} {c:.3g}" for n, c in sorted(off.items())))
    if not any(table.values()):
        return
    print(f"\n{'row':18s}{'whole':>12s}{'recombined':>12s}" + "".join(f"{f'sweep {k}':>10s}" for k in table) + "   (delta to whole, %)")
    for name in whole.meas:
        if value(wres, name) is not None and any(name in t for t in table.values()):
            ref = value(wres, name)
            print(f"{name:18s}{ref:12.5g}{pct(value(rres, name), ref):12.3f}" + "".join(f"{pct(t.get(name), ref):10.3f}" for t in table.values()))


# ------------------------------------------------------------------ cuts of known strength


def ladder(sweeps: int = 8) -> None:
    """Source resistance Zout into a 1 kOhm reader, cut between them, cold start, no board. The partitioner
    keeps these nets together, so the two halves are written by hand."""
    tail = {"resistor": "R2 x 0 1k\n", "RC": "R2 x y 1k\nC2 y 0 100n\n",
            "rectifier": "R2 x y 1k\nD1 y z DX\nC3 z 0 1u\nR3 z 0 10k\n.model DX D(IS=2.52n RS=0.568 N=1.752 CJO=4p)\n"}
    end = ".tran 1u 4m 0 1u\n.options reltol=1e-4\n.end\n"

    def run(text: str, vec: str) -> Wave:
        return _wave(simulate("l.cir", "* ladder\n" + text + end, [vec])["captures"][vec])

    print(f"{'reader':10s}{'Zout/Zin':>9s} {'load':8s}{'sweeps <2 %':>12s}{'ratio':>8s}   error to the uncut circuit per sweep, %")
    for reader, part_b in tail.items():
        for zout in (10, 100, 300, 1000, 3000):
            part_a = f"VIN in 0 SIN(1 1 1k)\nR1 in x {zout}\nC1 x 0 100p\n"
            ref = run(part_a + part_b, "v(x)")
            for kind in ("signal", "power"):  # signal: R/C fit when it is good; power: always replay the current
                v, i, err, model = (np.array([0.0]), np.array([0.0])), None, [], "none"
                for _ in range(sweeps):
                    lines: List[str] = []
                    if i is not None:
                        lines, desc = _load_lines("x", v, [i], kind)
                        model = desc["model"]
                    v = run(part_a + "".join(ln.replace("{node}", "x").replace("{name}", "x") + "\n" for ln in lines), "v(x)")
                    ib = run(f"VB x 0 {_pwl(*v)}\n{part_b}", "i(vb)")
                    i = (ib[0], -ib[1])
                    err.append(_compare(ref, v)[0])
                n = next((k + 1 for k in range(sweeps) if max(err[k:]) < 2), None)
                ratio = err[1] / err[0]
                print(f"{reader:10s}{zout / 1000:9.2f} {model:8s}{str(n or 'never'):>12s}{ratio:8.2g}   " + " ".join(f"{e:.2g}" for e in err))
                if model == "current":
                    break  # no R/C fit for this reader: the replayed current would repeat the same runs


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    for what, arg in (("deck", "name"), ("chain", "stages")):
        q = sub.add_parser(what)
        q.add_argument(arg, type=int if what == "chain" else str)
        q.add_argument("--profile", default="rev1")
        q.add_argument("--mode", choices=("matrix", "ideal"), default="matrix", help="matrix: on the boards; ideal: perfect wiring")
        q.add_argument("--sweeps", type=int, default=3)
        q.add_argument("--order", type=lambda s: [int(v) for v in s.split(",")], help="Sub-CCT order, upstream first (default 1,2,...)")
        q.add_argument("--jacobi", action="store_true", help="every Sub-CCT reads the previous sweep (they can run in parallel)")
        q.add_argument("--load", choices=("conductance", "current"), default="conductance",
                       help="how a reader's draw on a power net is put on its owner (current = stage 5's way)")
        q.add_argument("--open", nargs="*", default=[], metavar="NET", help="rails to keep replaying from the whole run")
        q.add_argument("--tstop", help="stop the runs here instead, e.g. 4m")
        q.add_argument("--cold", action="store_true", help="start without the whole-design run")
    sub.add_parser("ladder")
    args = ap.parse_args()
    if args.what == "ladder":
        ladder()
    elif args.what == "chain":
        relax(*split("chain.cir", gain_chain(args.stages), args.profile), args)
    else:
        relax(*load_design(args.name, args.profile), args)


if __name__ == "__main__":
    main()
