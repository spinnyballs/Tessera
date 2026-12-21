"""How far the power-bay relay matrix can shrink (docs/hardware/power-relay-study.md).

    python scripts/power_relay_matrix.py                          # presets, repo decks, golden circuits
    python scripts/power_relay_matrix.py --deck path/to/deck.cir  # plus your own decks
    python scripts/power_relay_matrix.py --trials 200             # fewer random designs

The router wires every power-bay relay pin (P1-P4) to every one of the 6 power buses: 24 crosspoints a
bay, 48 a module. This script tries smaller matrices. It changes nothing in the twin: a matrix here is
a table of which pin reaches which bus, checked two ways.

* **Twin rule:** the crosspoints are deleted from a throwaway ``AutoRouter`` graph and the real router
  routes the circuit again.
* **Electrical rule:** the same nets, but a bus that is tied straight to a live rail (``PWR_VIN_BUS`` to
  ``VIN_PWR``, ``PWR_PGND_BUS`` to ``PGND``) may only carry a net that belongs on that rail. The router does not
  check this today. This rule also knows two private connections a matrix can add between partner bays: a
  partner link (one switch from P2 to the partner bay's P1) and a sense switch (P4 to the partner bay's P2).

1. What the repo's circuits put on the power buses, and which of them sit on a live rail's bus.
2. Candidate matrices: switches per module, and which circuits still route under each rule.
3. The smallest matrix that routes every repo circuit (exact search), with and without the partner link.
4. Headroom: random multi-converter designs on each candidate.
"""

from __future__ import annotations

import argparse
import itertools
import random
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
for p in (ROOT, REPO, Path(__file__).resolve().parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from reroute_report import decks  # noqa: E402
from studio.backend.simulated import PRESETS  # noqa: E402
from virtual_bench.bench_api import VirtualBench  # noqa: E402
from virtual_bench.design_ir import parse_spice_design  # noqa: E402
from virtual_bench.design_map import map_design  # noqa: E402
from virtual_bench.partitioner import partition_design  # noqa: E402
from virtual_bench.placer import apply_placement  # noqa: E402
from virtual_bench.router import POWER_BUSES, POWER_RAIL_TO_BUS, LogicalNet  # noqa: E402
from virtual_bench.spec import BOARD_PROFILES, FULL_POWER_MATRIX, BoardSpec, build_board_spec  # noqa: E402

PINS = (1, 2, 3, 4)
SHORT = {"PWR_VIN_BUS": "VIN", "PWR_VOUT_BUS": "VOUT", "PWR_PGND_BUS": "PGND", "PWR_LOAD_BUS": "LOAD",
         "PWR_AUX_BUS0": "AUX0", "PWR_AUX_BUS1": "AUX1"}
TODAY = tuple(SHORT.values())
RAIL_BUS = {rail: SHORT[bus] for rail, bus in POWER_RAIL_TO_BUS.items()}
NO_BUS = "-"  # joined without a shared bus (partner link, or the PGND plane)


# ------------------------------------------------------------------------------- circuits


@dataclass(frozen=True)
class PowerNet:
    name: str
    pins: Tuple[Tuple[str, int], ...]  # (bay, pin) on power-relay pins
    eload: bool = False
    scope: bool = False
    rail: Optional[str] = None
    off_fabric: bool = False  # an endpoint no power bus can reach (an analog pin): never routes
    i_ma: float = 0.0
    v_max: float = 0.0


@dataclass
class Circuit:
    name: str
    profile: str
    nets: List[PowerNet]
    vin_live: bool  # a bay's VIN_PWR pad is powered, so PWR_VIN_BUS is live
    bench: Optional[VirtualBench] = None
    routes_today: bool = True


def old_matrix_spec(profile: str) -> BoardSpec:
    """The board as it was when the study was done: every pin to every bus, 48 switches a module."""
    return replace(build_board_spec(profile), power_matrix=FULL_POWER_MATRIX)


def power_nets(bench: VirtualBench) -> List[PowerNet]:
    """The nets the router classes as power nets, read from its own classifier."""
    work, _ = bench.router._prepare_work(list(bench.nets), bench.seated_tiles, bench.bay_rails)
    out = []
    for _, cls, net, parsed, nodes in work:
        rails = [n for n in nodes if n in POWER_RAIL_TO_BUS]
        if cls != "POWER_HIGH_I" and not (cls == "RAIL" and rails):
            continue
        pins, off = [], False
        for pe in parsed:
            if pe.kind == "BAY_PIN":
                if pe.pin_num in bench.spec.bays[pe.bay_id].power_relay_pins:
                    pins.append((pe.bay_id, pe.pin_num))
                else:
                    off = True
        out.append(PowerNet(net.name, tuple(dict.fromkeys(pins)), "ELOAD" in nodes,
                            any(n.startswith("SCOPE") for n in nodes), rails[0] if rails else None, off,
                            net.est_current_ma, net.max_voltage_v))
    return out


def _vin_live(bench: VirtualBench) -> bool:
    return any(abs(r.get("VIN_PWR", 0.0)) > 0 for r in bench.bay_rails.values())


def _circuit(name: str, profile: str, bench: VirtualBench) -> Circuit:
    nets = power_nets(bench)
    names = {n.name for n in nets}
    failed = bench.last_routing is None or any(n in names for n, _ in bench.last_routing.failed_nets)
    return Circuit(name, profile, nets, _vin_live(bench), bench, not failed)


def repo_circuits(extra: Sequence[Path]) -> List[Circuit]:
    out: List[Circuit] = []
    for path in decks() + list(extra):
        files = {path.name: path.read_text(encoding="utf-8")}
        for lib in path.parent.glob("*.lib"):
            files[lib.name] = lib.read_text(encoding="utf-8")
        dmap = map_design(parse_spice_design(path.name, files))
        for profile in BOARD_PROFILES:
            spec = old_matrix_spec(profile)
            for sc in partition_design(dmap, spec, loop_local=True).subccts:
                if not sc.fits or sc.placement is None or not sc.placement.nets:
                    continue
                bench = VirtualBench(spec)
                apply_placement(bench, sc.placement)
                out.append(_circuit(f"{path.stem}:{sc.name}", profile, bench))
    for pid, preset in PRESETS.items():
        for profile in BOARD_PROFILES:
            spec = old_matrix_spec(profile)
            if any(b not in spec.bays for b in preset["tiles"]):
                continue
            bench = VirtualBench(spec)
            for bay, part in preset["tiles"].items():
                bench.place_tile(bay, part)
            for bay, rails in preset["rails"].items():
                for rail, v in rails.items():
                    bench.set_rail(bay, rail, float(v))
            for n in preset["nets"]:
                bench.connect_net(LogicalNet(**{**n, "endpoints": [tuple(e) for e in n["endpoints"]]}))
            bench.route_all()
            out.append(_circuit(f"preset {pid}", profile, bench))
    return out


# ------------------------------------------------------------------------------- matrices


@dataclass(frozen=True)
class Matrix:
    """Which power-bay pin reaches which bus. The same in every bay, so bays stay interchangeable."""

    name: str
    taps: Dict[int, Tuple[str, ...]] = field(hash=False)
    #: P3 wired straight to the PGND plane (no switch)
    p3_ground: bool = False
    #: a switch opens the VIN and PGND bus ties, so those buses can carry any net while no net needs the rail
    tie_switch: bool = False
    #: one switch a bay from P2 straight to the partner bay's P1 (no bus): a converter's switch node
    link: bool = False
    #: P4 is a sense pin: one low-current switch to the partner bay's P2, instead of bus taps
    sense: bool = False
    #: buses the E-load and the VOUT terminal reach (switches on the backplane, one set per board)
    eload: Tuple[str, ...] = ("LOAD", "VOUT")
    vout: Tuple[str, ...] = ("VOUT",)

    @property
    def new_hardware(self) -> bool:
        return self.link or self.sense or any(b not in TODAY for t in self.taps.values() for b in t) or (
            self.eload != ("LOAD", "VOUT") or self.vout != ("VOUT",))

    def power_per_bay(self) -> int:
        return sum(len(self.taps.get(p, ())) for p in PINS) + self.link

    def backplane(self) -> int:
        """E-load and VOUT-terminal switches, plus the two bus-tie switches (a bare tie is copper)."""
        return len(self.eload) + (len(self.vout) if len(self.vout) > 1 else 0) + 2 * self.tie_switch

    def cells(self) -> str:
        parts = [f"P{p}: " + (" ".join(self.taps.get(p, ())) or "no bus") for p in PINS]
        if self.p3_ground:
            parts[2] = "P3: fixed to PGND"
        if self.sense:
            parts[3] = "P4: sense switch to the partner's P2"
        if self.link:
            parts[1] += " + link to the partner's P1"
        return "; ".join(parts) + f". E-load on {' '.join(self.eload)}; VOUT terminal on {' '.join(self.vout)}."


FREE4 = ("AUX0", "AUX1", "LOAD", "VOUT")
FREE3 = ("AUX0", "AUX1", "LOAD")
FREE5 = ("AUX0", "AUX1", "AUX2", "LOAD", "VOUT")
_ALL3 = {p: TODAY for p in (1, 2, 4)}
MATRICES: List[Matrix] = [
    Matrix("A. Today: every pin to every bus", {p: TODAY for p in PINS}),
    Matrix("B. VIN, VOUT, PGND, LOAD only", {p: ("VIN", "VOUT", "PGND", "LOAD") for p in PINS}),
    Matrix("C. A with P3 fixed to PGND", _ALL3, p3_ground=True),
    Matrix("D. C with switched VIN and PGND bus ties", _ALL3, p3_ground=True, tie_switch=True),
    Matrix("E. Non-rail buses only, no partner link", {1: ("VIN", *FREE4), 2: FREE4, 4: FREE4}, p3_ground=True),
    Matrix("F. E with partner link and sense switch", {1: ("VIN", *FREE4), 2: FREE4}, p3_ground=True, link=True, sense=True),
    Matrix("G. Four shared buses, E-load and VOUT on all", {1: ("VIN", *FREE4), 2: FREE4}, p3_ground=True, link=True, sense=True,
           eload=FREE4, vout=FREE4),
    Matrix("H. Three shared buses, E-load and VOUT on all", {1: ("VIN", *FREE3), 2: FREE3}, p3_ground=True, link=True, sense=True,
           eload=FREE3, vout=FREE3),
    Matrix("I. Five shared buses, E-load and VOUT on all", {1: ("VIN", *FREE5), 2: FREE5}, p3_ground=True, link=True, sense=True,
           eload=FREE5, vout=FREE5),
]

Way = Tuple[str, FrozenSet[Tuple[str, str]]]  # (bus or NO_BUS, switches it closes as (pin or tap, bus))


def ways(net: PowerNet, m: Matrix, spec: BoardSpec, vin_live: bool, vin_used: bool, pgnd_used: bool,
         electrical: bool) -> List[Way]:
    """Every way to join this net on ``m``: which bus, and which switches it needs."""
    if net.off_fabric:
        return []
    pins = [p for p in net.pins if not (p[1] == 3 and m.p3_ground)]
    if len(pins) != len(net.pins):
        # P3 is on the PGND plane: fine for a ground net made only of P3 pins, impossible otherwise
        return [(NO_BUS, frozenset())] if net.rail == "PGND" and not pins else []
    # groups of pins already joined by partner switches; each group then needs one tap on the bus
    group = {p: p for p in pins}
    local: Set[Tuple[str, str]] = set()
    for (bay, pin) in pins:
        mate = spec.bays[bay].span_2u_partner
        if pin == 4 and m.sense:
            if (mate, 2) not in group:
                return []  # the sense switch only reaches the partner's P2
            group[(bay, 4)] = (mate, 2)
            local.add(("P4", "sense"))
        if pin == 1 and m.link and (mate, 2) in group:
            group[(bay, 1)] = (mate, 2)
            local.add(("P2", "link"))
    groups: Dict[Tuple[str, int], List[int]] = {}
    for p in pins:
        root = group[p]
        while group[root] != root:
            root = group[root]
        if p[1] != 4 or not m.sense:
            groups.setdefault(root, []).append(p[1])
    if len(groups) == 1 and not (net.eload or net.scope or net.rail):
        return [(NO_BUS, frozenset(local))]
    out: List[Way] = []
    buses = list(dict.fromkeys(b for t in m.taps.values() for b in t))
    for b in buses:
        if net.rail == "VOUT_PWR":
            if b not in m.vout:
                continue
        elif net.rail and b != RAIL_BUS[net.rail]:
            continue
        if net.eload and b not in m.eload:
            continue
        if electrical and b == "VIN" and net.rail != "VIN_PWR" and vin_live and (vin_used or not m.tie_switch):
            continue
        if electrical and b == "PGND" and net.rail != "PGND" and (pgnd_used or not m.tie_switch):
            continue
        choices = [[p for p in g if b in m.taps.get(p, ())] for g in groups.values()]
        if not all(choices):
            continue
        extra = set(local)
        if net.eload:
            extra.add(("E-load", b))
        if net.rail == "VOUT_PWR" and len(m.vout) > 1:
            extra.add(("VOUT terminal", b))
        for pick in itertools.product(*choices):
            out.append((b, frozenset(extra | {(f"P{p}", b) for p in pick})))
    return out


def _all_ways(nets: Sequence[PowerNet], m: Matrix, spec: BoardSpec, vin_live: bool, electrical: bool) -> List[List[Way]]:
    vin = any(n.rail == "VIN_PWR" for n in nets)
    gnd = any(n.rail == "PGND" for n in nets)
    return [ways(n, m, spec, vin_live, vin, gnd, electrical) for n in nets]


def routes(nets: Sequence[PowerNet], m: Matrix, spec: BoardSpec, vin_live: bool, electrical: bool) -> bool:
    """One bus per net (bipartite matching); a NO_BUS way always fits."""
    cands = [list(dict.fromkeys(b for b, _ in w)) for w in _all_ways(nets, m, spec, vin_live, electrical)]
    owner: Dict[str, int] = {}

    def grow(i: int, seen: Set[str]) -> bool:
        for b in cands[i]:
            if b == NO_BUS:
                return True
            if b in seen:
                continue
            seen.add(b)
            if b not in owner or grow(owner[b], seen):
                owner[b] = i
                return True
        return False

    return all(grow(i, set()) for i in range(len(cands)))


def routes_in_twin(c: Circuit, m: Matrix) -> bool:
    """Delete the missing crosspoints from a fresh router's graph and route for real."""
    bench = VirtualBench(c.bench.spec)
    g = bench.router.base_graph
    for bid, bay in c.bench.spec.bays.items():
        for p in bay.power_relay_pins:
            for bus in POWER_BUSES:
                fixed = p == 3 and m.p3_ground and SHORT[bus] == "PGND"  # copper instead of a switch
                if SHORT[bus] not in m.taps.get(p, ()) and not fixed:
                    g.remove_edge(f"{bid}.P{p}", bus)
    res = bench.router.route(list(c.bench.nets), c.bench.seated_tiles, bay_rails=c.bench.bay_rails)
    names = {n.name for n in c.nets}
    return not any(n in names for n, _ in res.failed_nets)


# ------------------------------------------------------------------------------- report


def power_bays_per_module(spec: BoardSpec) -> int:
    return len(spec.zone_bays("POWER")) // max(1, spec.num_modules)


def section_usage(circs: List[Circuit]) -> None:
    print("## 1. What the circuits put on the power buses\n")
    use = [c for c in circs if c.nets]
    print(f"{len(circs)} routed circuits (Sub-CCT x profile), {len(use)} with power-bus nets.\n")
    cells: Dict[Tuple[int, str], int] = {}
    shorts: Dict[Tuple[str, str], List[str]] = {}
    pairs = local = sense = sense_local = 0
    for c in use:
        by = {a.net_name: a for a in c.bench.last_routing.allocations}
        for n in c.nets:
            a = by.get(n.name)
            if a is None or a.resource not in SHORT:
                continue
            for bay, p in n.pins:
                cells[(p, SHORT[a.resource])] = cells.get((p, SHORT[a.resource]), 0) + 1
                if p == 4:
                    sense += 1
                    sense_local += (c.bench.spec.bays[bay].span_2u_partner, 2) in n.pins
            if len(n.pins) == 2 and {p for _, p in n.pins} == {1, 2} and not (n.eload or n.scope or n.rail):
                pairs += 1
                local += c.bench.spec.bays[n.pins[0][0]].span_2u_partner == n.pins[1][0]
            if (a.resource == "PWR_VIN_BUS" and n.rail != "VIN_PWR" and c.vin_live) or (
                    a.resource == "PWR_PGND_BUS" and n.rail != "PGND"):
                shorts.setdefault((c.name, f"{n.name} ({n.v_max:g} V) on {a.resource}"), []).append(c.profile)
    print("| Pin | " + " | ".join(TODAY) + " |\n| :-- |" + " ---: |" * len(TODAY))
    for p in PINS:
        print(f"| P{p} | " + " | ".join(str(cells.get((p, b), 0)) for b in TODAY) + " |")
    print(f"\nP2-to-P1 nets with nothing else on them: {pairs}, of which {local} join partner bays of one module.")
    print(f"P4 pins on a net: {sense}, of which {sense_local} sense the partner bay's P2.")
    print("\nNets the router puts on a bus that is tied straight to a live rail:\n")
    print("| Circuit | Net and bus | Profiles |\n| :-- | :-- | :-- |")
    for (name, what), profs in sorted(shorts.items()):
        print(f"| {name} | {what} | {', '.join(profs)} |")
    print()


def _targets(circs: List[Circuit]) -> List[Circuit]:
    return [c for c in circs if c.nets and c.routes_today]


def section_candidates(circs: List[Circuit]) -> None:
    print("## 2. Candidate matrices\n")
    todo = _targets(circs)
    print(f"{len(todo)} circuits put nets on the power buses and route today.\n")
    print("| Matrix | Power switches a module | Sense switches a module | Backplane switches | Twin rule | Electrical rule "
          "| Fails the electrical rule |")
    print("| :-- | ---: | ---: | ---: | ---: | ---: | :-- |")
    for m in MATRICES:
        twin = "new hardware"
        if not m.new_hardware:
            real = [routes_in_twin(c, m) for c in todo]
            twin = f"{sum(real)}/{len(todo)}"
            for c, r in zip(todo, real):  # the matching used below must agree with the real router
                assert routes(c.nets, m, c.bench.spec, c.vin_live, False) == r, (c.name, c.profile, m.name)
        bad = [c for c in todo if not routes(c.nets, m, c.bench.spec, c.vin_live, True)]
        n = power_bays_per_module(todo[0].bench.spec)
        print(f"| {m.name} | {n * m.power_per_bay()} | {n * m.sense} | {m.backplane()} | {twin} | {len(todo) - len(bad)}/{len(todo)} | "
              f"{', '.join(sorted({c.name for c in bad})) or '-'} |")
    print("\n" + "\n".join(f"- **{m.name}**: {m.cells()}" for m in MATRICES) + "\n")


def smallest(circs: List[Circuit], full: Matrix, bays: int) -> Optional[Tuple[int, List[FrozenSet[Tuple[str, str]]]]]:
    """Fewest switches on a board of ``bays`` power bays that route every circuit (branch and bound).

    A bay switch is built once per bay, a backplane switch once.
    """
    def cost(taps: FrozenSet[Tuple[str, str]]) -> int:
        return sum(bays if t[0].startswith("P") else 1 for t in taps)

    options: Set[FrozenSet[FrozenSet[Tuple[str, str]]]] = set()
    for c in circs:
        found: Set[FrozenSet[Tuple[str, str]]] = set()
        for pick in itertools.product(*_all_ways(c.nets, full, c.bench.spec, c.vin_live, True)):
            real = [b for b, _ in pick if b != NO_BUS]
            if len(set(real)) == len(real):
                found.add(frozenset().union(*(t for _, t in pick)))
        if not found:
            return None
        options.add(frozenset(s for s in found if not any(o < s for o in found)))
    opts = sorted(options, key=len)
    best_n = 10 ** 6
    best: Set[FrozenSet[Tuple[str, str]]] = set()
    seen: Set[Tuple[int, FrozenSet[Tuple[str, str]]]] = set()

    def walk(i: int, cur: FrozenSet[Tuple[str, str]]) -> None:
        nonlocal best_n, best
        if cost(cur) > best_n or (i, cur) in seen:
            return
        seen.add((i, cur))
        if i == len(opts):
            if cost(cur) < best_n:
                best_n, best = cost(cur), set()
            best.add(cur)
            return
        for s in sorted(opts[i], key=lambda x: (cost(x - cur), sorted(x))):
            walk(i + 1, cur | s)

    walk(0, frozenset())
    return best_n, sorted(best, key=sorted)


def _show(s: FrozenSet[Tuple[str, str]]) -> str:
    return "; ".join(f"{w}: " + " ".join(sorted(b for q, b in s if q == w)) for w in sorted({q for q, _ in s}, key=lambda w: (w[0] != "P", w)))


def section_smallest(circs: List[Circuit]) -> None:
    print("## 3. The smallest matrix that routes every circuit (electrical rule, exact search)\n")
    todo = _targets(circs)
    spec = max((c.bench.spec for c in todo), key=lambda s: len(s.bays))
    bays, mods = len(spec.zone_bays("POWER")), spec.num_modules
    rows = [
        ("Buses and ties as today", Matrix("", {p: TODAY for p in PINS})),
        ("As today, VIN and PGND ties switched", Matrix("", _ALL3, True, True)),
        ("Partner link and sense switch", Matrix("", {1: TODAY, 2: TODAY}, True, link=True, sense=True)),
        ("The same, E-load and VOUT terminal on every shared bus",
         Matrix("", {1: TODAY, 2: TODAY}, True, link=True, sense=True, eload=FREE4, vout=FREE4)),
    ]
    print("| Fabric | Switches a module (power + sense) | Backplane switches | Ties for smallest | One of them |\n"
          "| :-- | ---: | ---: | ---: | :-- |")
    for label, full in rows:
        got = smallest(todo, full, bays)
        if got is None:
            lost = sorted({c.name for c in todo if not routes(c.nets, full, c.bench.spec, c.vin_live, True)})
            print(f"| {label} | impossible | - | - | no safe bus assignment for {', '.join(lost)} |")
            continue
        s = got[1][0]
        sense = sum(1 for t in s if t == ("P4", "sense"))
        power = sum(1 for t in s if t[0].startswith("P")) - sense
        back = sum(1 for t in s if not t[0].startswith("P")) + 2 * full.tie_switch
        print(f"| {label} | {power * bays // mods} + {sense * bays // mods} | {back} | {len(got[1])} | {_show(s)} |")
    print()


def random_power_design(rng: random.Random, spec: BoardSpec, use_bays: int, packed: bool) -> Tuple[List[PowerNet], bool]:
    """Converter strings built from the catalog power tiles until ``use_bays`` power bays are full.

    A string is a buck (IC tile, then inductor tile), optionally with an input shunt fed from the VIN
    rail or an output shunt, or a single shunt; a string may be fed from the one before it. Outputs go to
    the E-load, then the VOUT terminal, then nowhere. ``packed`` seats a buck's two tiles in partner bays
    (what the placer does with the repo's decks); otherwise tiles sit anywhere.
    """
    pairs = [(b, spec.bays[b].span_2u_partner) for b in spec.zone_bays("POWER") if b < (spec.bays[b].span_2u_partner or "")]
    pairs = pairs[: use_bays // 2]
    free_pairs, singles = list(pairs), []
    if not packed:
        singles = [b for p in pairs for b in p]
        rng.shuffle(singles)

    def pair() -> Tuple[str, str]:
        return free_pairs.pop(0) if packed else (singles.pop(), singles.pop())

    def single() -> str:
        if not singles:
            singles.extend(free_pairs.pop(0))
        return singles.pop(0)

    room = lambda: 2 * len(free_pairs) + len(singles)  # noqa: E731
    can_pair = lambda extra: (len(free_pairs) >= 1 + (extra and not singles)) if packed else len(singles) >= 2 + extra  # noqa: E731
    nets: List[PowerNet] = []
    vin_pins: List[Tuple[str, int]] = []
    terminals = [{"eload": True}, {"rail": "VOUT_PWR"}]
    vin_live = False

    def net(kind: str, pins: List[Tuple[str, int]], **kw) -> None:
        if len(pins) + bool(kw) >= 2:
            nets.append(PowerNet(f"{kind}{len(nets)}", tuple(pins), **kw))

    def finish(pins: List[Tuple[str, int]]) -> None:
        net("out", pins, **(terminals.pop(0) if terminals else {}))

    out: Optional[List[Tuple[str, int]]] = None  # an open output the next string may hang on
    while room():
        kinds = ["shunt"] + ["buck"] * 3 * can_pair(0) + ["buck_in_shunt", "buck_out_shunt"] * can_pair(1)
        kind = rng.choice(kinds)
        feed, out = out, None
        vin_live = True
        if kind == "shunt":
            s = single()
            if feed is not None and rng.random() < 0.8:
                net("feed", feed + [(s, 1)])
            else:
                if feed is not None:
                    finish(feed)
                vin_pins.append((s, 1))
            out = [(s, 2)]
            continue
        ic, ind = pair()
        if rng.random() < 0.5:
            ic, ind = ind, ic
        extra = single() if kind != "buck" else None
        if feed is not None and kind != "buck_in_shunt" and rng.random() < 0.3:
            net("cascade", feed + [(ic, 1)])  # second stage fed from the first
        elif feed is not None:
            finish(feed)
        if kind == "buck_in_shunt":
            vin_pins.append((extra, 1))
            net("ishunt", [(extra, 2), (ic, 1)])
        net("sw", [(ic, 2), (ind, 1)])
        out = [(ind, 2), (ic, 4)]
        if kind == "buck_out_shunt":
            net("oshunt", out + [(extra, 1)])
            out = [(extra, 2)]
    if out is not None:
        finish(out)
    if vin_pins:
        net("vin", vin_pins, rail="VIN_PWR")
    return nets, vin_live


def section_headroom(trials: int) -> None:
    print("## 4. Headroom: random multi-converter designs that route (electrical rule)\n")
    spec = next(s for s in map(old_matrix_spec, BOARD_PROFILES) if s.hierarchical)
    per, total = power_bays_per_module(spec), len(spec.zone_bays("POWER"))
    cases = [(f"{n} bays used", n, True) for n in range(per, total + 1, per)] + [(f"{total} bays, seated at random", total, False)]
    designs = {}
    for label, bays, packed in cases:
        rng = random.Random(label)
        designs[label] = [random_power_design(rng, spec, bays, packed) for _ in range(trials)]
    print("| Matrix | Power switches a module | " + " | ".join(c[0] for c in cases) + " |")
    print("| :-- | ---: |" + " ---: |" * len(cases))
    for m in MATRICES:
        shares = [100.0 * sum(routes(n, m, spec, v, True) for n, v in designs[c[0]]) / trials for c in cases]
        print(f"| {m.name} | {per * m.power_per_bay()} | " + " | ".join(f"{s:.1f} %" for s in shares) + " |")
    base = next(m for m in MATRICES if m.name.startswith("G."))
    pool = designs[cases[-2][0]]
    share = lambda m: 100.0 * sum(routes(n, m, spec, v, True) for n, v in pool) / trials  # noqa: E731
    print(f"\nMatrix G with one switch per bay removed ({cases[-2][0]}):\n\n| Removed | Designs that still route |\n| :-- | ---: |")
    print(f"| nothing | {share(base):.1f} % |")
    drops = [(f"P{p} to {b}", replace(base, taps={q: tuple(x for x in t if (q, x) != (p, b)) for q, t in base.taps.items()}))
             for p, b in ((1, "VIN"), (1, "AUX0"), (2, "AUX0"))]
    drops += [("partner link", replace(base, link=False)), ("sense switch", replace(base, sense=False))]
    for label, m in drops:
        print(f"| {label} | {share(m):.1f} % |")
    print()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--deck", type=Path, action="append", default=[], help="another SPICE deck to include (repeatable)")
    ap.add_argument("--trials", type=int, default=2000, help="random designs per column (default 2000)")
    args = ap.parse_args()
    circs = repo_circuits(args.deck)
    section_usage(circs)
    section_candidates(circs)
    section_smallest(circs)
    section_headroom(args.trials)


if __name__ == "__main__":
    main()
