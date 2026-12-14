"""Split an imported design into Sub-CCTs that each fit one board (ADR-002 §5, issue #45).

The partitioner works on a :class:`~virtual_bench.design_map.DesignMap`:

* **Units.** Parts that need a bay (``TILE``, ``PASSIVE``, ``BLANK``) are the things it moves. Parts a
  tile already carries (``ABSORBED``) move with that tile. Feedback loops are found as strongly
  connected components of a signal-flow graph and merged into one unit, so a loop is never cut.
* **Signal flow.** An ``out`` pin drives its net, an ``in``/``supply`` pin reads it, bidirectional
  tile pins (I2C) go both ways. A passive conducts both ways, except that a net driven by a
  low-impedance output (op-amp, regulator, source) only feeds into it: the divider below an op-amp
  output does not drive the op-amp back. Ground, bench rails and simulation-only data links carry
  no signal flow.
* **Fit.** A group fits when the placer seats every part on the board profile (bays per zone, 2U
  pairs, RC banks, passive pairs). Taps for boundary ports come from the profile's AWG and scope
  budget; ports past the budget are kept but marked ``SIM-ONLY``. With ``verify`` each Sub-CCT is
  also routed and checked by ERC (voltage ceilings, lanes, contention).
* **Objective.** Fewest boundary nets, weighted so cuts land on low-impedance driven nodes (weight 1)
  rather than high-impedance nodes (8) or bidirectional buses (20). Greedy growth in signal-flow order,
  then single-unit moves and group merges while the cost drops.

Nothing here assumes a bay count: every budget comes from the :class:`~virtual_bench.spec.BoardSpec`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

import networkx as nx

from .bench_api import VirtualBench
from .design_ir import _VEC_IN_EXPR as _VEC
from .design_ir import ImportIssue
from .design_map import DesignMap, MappedPart
from .loop_local import find_loop_groups
from .pin_maps import TILE_PIN_MAPS
from .placer import BoundaryPort, Placement, apply_placement, place_parts
from .spec import BoardSpec

__all__ = ["SubCct", "Partition", "partition_design", "check_partition", "PLACEABLE"]

PLACEABLE = ("TILE", "PASSIVE", "BLANK", "SKIPPED")  # SKIPPED parts take no bay but go with their neighbours
#: Parts that stand in by instrument or exist only in simulation: every Sub-CCT that touches them gets them.
_SHARED = ("SOURCE", "OFFBOARD", "SIM_ONLY", "SUPPLY")
_FLOW_KINDS = ("signal", "power")
_MCU_TILES = ("RP2040_XIAO", "ESP32C3_MINI")

W_DRIVEN = 1.0  # op-amp / regulator / buffer output: cheap to replay
W_POWER = 2.0  # a regulated power net: the next Sub-CCT takes it from the bench supply
W_INSTRUMENT = 0.5  # already driven by an instrument: each Sub-CCT gets its own tap
W_HIGH_Z = 8.0  # undriven node (summing node, divider middle): replaying it changes the circuit
W_BUS = 20.0  # bidirectional bus (I2C): cannot be replayed by an AWG
W_VIRTUAL = 0.25  # data that only exists in simulation
W_SIM_ONLY_PORT = 3.0  # each boundary port past the tap budget
W_SUBCCT = 0.5  # small pressure towards fewer Sub-CCTs


@dataclass
class SubCct:
    index: int
    refs: List[str]  # parts that need a bay, plus what their tiles carry
    attached: List[str] = field(default_factory=list)  # instruments, sim-only parts and parasitics that go with it
    bays: Dict[str, int] = field(default_factory=dict)  # zone -> bays used
    ports: List[dict] = field(default_factory=list)
    fits: bool = True
    unplaced: List[dict] = field(default_factory=list)
    upstream: List[int] = field(default_factory=list)
    routing: Optional[dict] = None
    erc: Optional[dict] = None
    placement: Optional[Placement] = None
    #: ADR-003 project tiles on (loops ride on their IC tile) or off (loop parts go through the matrix)
    loop_local: bool = True

    @property
    def name(self) -> str:
        return f"S{self.index}"

    def boundary(self) -> List[BoundaryPort]:
        # a coupling port is replayed in simulation only: it takes no instrument tap
        return [BoundaryPort(p["net"], "drive" if p["direction"] == "drive" else "observe", p["kind"])
                for p in self.ports if p["direction"] in ("drive", "observe") and p["kind"] != "coupling"]

    def to_dict(self, *, placement: bool = False) -> dict:
        d = {
            "index": self.index, "name": self.name, "refs": list(self.refs), "attached": list(self.attached),
            "bays": dict(self.bays), "ports": [dict(p) for p in self.ports], "fits": self.fits,
            "unplaced": list(self.unplaced), "upstream": list(self.upstream), "routing": self.routing, "erc": self.erc,
            "loop_local": self.loop_local,
        }
        if placement and self.placement is not None:
            d["placement"] = self.placement.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "SubCct":
        sc = cls(index=int(d["index"]), refs=list(d.get("refs", [])), attached=list(d.get("attached", [])),
                 bays=dict(d.get("bays", {})), ports=[dict(p) for p in d.get("ports", [])], fits=bool(d.get("fits", True)),
                 unplaced=list(d.get("unplaced", [])), upstream=list(d.get("upstream", [])),
                 routing=d.get("routing"), erc=d.get("erc"), loop_local=bool(d.get("loop_local", True)))
        if d.get("placement"):
            sc.placement = Placement.from_dict(d["placement"])
        return sc


@dataclass
class Partition:
    profile: str
    method: str  # auto | manual
    subccts: List[SubCct]
    assign: Dict[str, int]  # placeable/absorbed part ref -> Sub-CCT index
    cut_nets: List[dict] = field(default_factory=list)
    loops: List[dict] = field(default_factory=list)
    cost: float = 0.0
    feasible: bool = True
    verified: bool = False
    budget: Dict[str, int] = field(default_factory=dict)
    issues: List[ImportIssue] = field(default_factory=list)

    @property
    def loop_local(self) -> bool:
        return all(s.loop_local for s in self.subccts) if self.subccts else True

    def subcct(self, index: int) -> Optional[SubCct]:
        return next((s for s in self.subccts if s.index == index), None)

    def summary(self) -> dict:
        ports = [p for s in self.subccts for p in s.ports]
        return {
            "profile": self.profile, "method": self.method, "subccts": len(self.subccts),
            "boundary_nets": len(self.cut_nets), "ports": len(ports),
            "sim_only_ports": sum(1 for p in ports if p.get("sim_only") and p["kind"] != "coupling"),
            "loops": len(self.loops), "cost": round(self.cost, 2), "feasible": self.feasible, "verified": self.verified,
            "project_tiles": self.loop_local,
        }

    def to_dict(self, *, placement: bool = False) -> dict:
        return {
            "format": "tessera.partition", "version": 1, "profile": self.profile, "method": self.method,
            "summary": self.summary(), "subccts": [s.to_dict(placement=placement) for s in self.subccts],
            "assign": dict(self.assign), "cut_nets": [dict(c) for c in self.cut_nets],
            "loops": [dict(lp) for lp in self.loops], "cost": self.cost, "feasible": self.feasible,
            "verified": self.verified, "budget": dict(self.budget), "issues": [i.to_dict() for i in self.issues],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Partition":
        return cls(
            profile=d["profile"], method=d.get("method", "auto"),
            subccts=[SubCct.from_dict(s) for s in d.get("subccts", [])],
            assign={k: int(v) for k, v in d.get("assign", {}).items()},
            cut_nets=[dict(c) for c in d.get("cut_nets", [])], loops=[dict(lp) for lp in d.get("loops", [])],
            cost=float(d.get("cost", 0.0)), feasible=bool(d.get("feasible", True)), verified=bool(d.get("verified", False)),
            budget=dict(d.get("budget", {})),
            issues=[ImportIssue(i["severity"], i["message"], i.get("where", "")) for i in d.get("issues", [])],
        )


# ---------------------------------------------------------------------------
# signal-flow analysis
# ---------------------------------------------------------------------------


class _Flow:
    """Units, nets and signal flow of one design map."""

    def __init__(self, dmap: DesignMap, *, loop_local: bool = True) -> None:
        self.dmap = dmap
        self.loop_local = loop_local
        by_ref = {p.ref: p for p in dmap.parts}
        self.by_ref = by_ref
        # part -> owning placeable part (absorbed parts follow their tile)
        owner: Dict[str, str] = {}
        for p in dmap.parts:
            if p.cls in PLACEABLE:
                owner[p.ref] = p.ref
        for p in dmap.parts:
            if p.cls == "ABSORBED" and p.absorbed_by in owner:
                owner[p.ref] = owner[p.absorbed_by]  # type: ignore[index]
        self.owner = owner
        self.placeable = [p.ref for p in dmap.parts if p.cls in PLACEABLE]

        # net properties
        self.flow_nets = [n for n in dmap.nets.values() if n.kind in _FLOW_KINDS]
        self.unit_drivers: Dict[str, Set[str]] = {}
        self.inst_driven: Set[str] = set()
        self.bus: Set[str] = set()
        self.touch: Dict[str, Set[str]] = {}  # net -> placeable owners on it
        for n in dmap.nets.values():
            drivers: Set[str] = set()
            touch: Set[str] = set()
            for ref, i in n.pins:
                p = by_ref[ref]
                d = p.directions[i] if i < len(p.directions) else "bidir"
                if ref in owner:
                    if d == "virtual":
                        if n.kind == "virtual":
                            touch.add(owner[ref])
                        continue
                    touch.add(owner[ref])
                    if d == "out" and p.cls != "ABSORBED":
                        drivers.add(owner[ref])
                    if d == "bidir" and p.cls in ("TILE", "BLANK", "SKIPPED") and p.kind == "X" and n.kind == "signal":
                        self.bus.add(n.name)
                elif p.cls == "SOURCE" and p.kind == "V" and i == 0:
                    self.inst_driven.add(n.name)
                elif p.cls in ("OFFBOARD", "SIM_ONLY") and d == "out":
                    self.inst_driven.add(n.name)
            self.unit_drivers[n.name] = drivers
            self.touch[n.name] = touch
        # A bus is a net where a part with a bidirectional pin (I2C, level shifter) meets another part.
        for name in list(self.bus):
            if len(self.touch[name]) < 2:
                self.bus.discard(name)

        # signal-flow graph: ("u", owner) and ("n", net) nodes
        g = nx.DiGraph()
        for ref in self.placeable:
            g.add_node(("u", ref))
        for n in self.flow_nets:
            g.add_node(("n", n.name))
            driven = bool(self.unit_drivers[n.name]) or n.name in self.inst_driven or n.kind == "power"
            for ref, i in n.pins:
                if ref not in owner:
                    continue
                p = by_ref[ref]
                u = ("u", owner[ref])
                d = p.directions[i] if i < len(p.directions) else "bidir"
                if d == "virtual":
                    continue
                if d == "out" and p.cls != "ABSORBED":
                    g.add_edge(u, ("n", n.name))
                elif d in ("in", "supply"):
                    g.add_edge(("n", n.name), u)
                else:  # bidir
                    passive_like = p.cls in ("PASSIVE", "ABSORBED") or p.kind in "RCL"
                    others_drive = bool(self.unit_drivers[n.name] - {owner[ref]}) or n.name in self.inst_driven
                    g.add_edge(("n", n.name), u)
                    if not (passive_like and (others_drive or (driven and owner[ref] not in self.unit_drivers[n.name]))):
                        g.add_edge(u, ("n", n.name))
        self.graph = g

        # feedback loops -> merged units
        self.unit_of: Dict[str, str] = {ref: ref for ref in self.placeable}
        self.loops: List[List[str]] = []
        for comp in nx.strongly_connected_components(g):
            units = sorted(x[1] for x in comp if x[0] == "u")
            if len(units) >= 2:
                # an RC filter is kept together too, but only a loop through an active part is reported
                if any(by_ref[r].cls != "PASSIVE" for r in units):
                    self.loops.append(units)
                head = units[0]
                for r in units:
                    self.unit_of[r] = head
        # Kelvin pairs: a part sensing both terminals of a shunt tile stays with the shunt (its sense pins)
        self.ties: List[Tuple[List[str], str]] = []
        for p in dmap.parts:
            if p.cls != "TILE" or not p.tile or p.ref not in owner:
                continue
            pm = TILE_PIN_MAPS[p.tile]
            if not any(f.sense_pin is not None for f in pm.functions()):
                continue
            ends = {dmap.node_net[nd] for nd in p.nodes}
            for q in dmap.parts:
                if q is p or q.ref not in owner or q.cls != "TILE":
                    continue
                on = {dmap.node_net[nd] for j, nd in enumerate(q.nodes) if j < len(q.directions) and q.directions[j] == "in"}
                if ends and ends <= on:
                    self.ties.append(([p.ref, q.ref], "Kelvin sense"))
        # ADR-003: an amplifier loop and its loop-local passives become one project tile
        for lg in (find_loop_groups(dmap) if loop_local else []):
            refs = [r for r in lg.amps + lg.passives if r in owner]
            if len(refs) > 1:
                self.ties.append((refs, "loop-local (project tile)"))
        for refs, _why in self.ties:
            heads = sorted({self.unit_of[r] for r in refs})
            for h in heads[1:]:
                for r, hh in list(self.unit_of.items()):
                    if hh == h:
                        self.unit_of[r] = heads[0]
        self.units: Dict[str, List[str]] = {}
        for ref in self.placeable:
            self.units.setdefault(self.unit_of[ref], []).append(ref)

        # simulation-only data links (ADC codes, sensor readings) point from the sensor/converter to the MCU
        self.virtual_driver: Dict[str, Set[str]] = {}
        order_g = g.copy()
        for n in dmap.nets.values():
            if n.kind != "virtual":
                continue
            owners = {owner[r] for r, _ in n.pins if r in owner}
            mcus = {o for o in owners if by_ref[o].tile in _MCU_TILES}
            src = owners - mcus if mcus else set()
            self.virtual_driver[n.name] = src
            for a in src:
                for b in mcus:
                    order_g.add_edge(("u", a), ("u", b))

        # signal-flow order of units (upstream first)
        cond = nx.condensation(order_g)
        topo = {c: i for i, c in enumerate(nx.topological_sort(cond))}
        mapping = cond.graph["mapping"]
        self.order_graph = order_g
        self.order: Dict[str, int] = {}
        for head, refs in self.units.items():
            self.order[head] = min(topo[mapping[("u", r)]] for r in refs)

        # net weights and unit adjacency
        self.weight: Dict[str, float] = {}
        for n in dmap.nets.values():
            if n.kind == "ground" or n.kind == "rail":
                continue
            self.weight[n.name] = self._net_weight(n.name)

    def _net_weight(self, name: str) -> float:
        n = self.dmap.nets[name]
        if n.kind == "virtual":
            return W_VIRTUAL
        if name in self.bus:
            return W_BUS
        if self.unit_drivers[name]:
            return W_POWER if n.kind == "power" else W_DRIVEN
        if name in self.inst_driven:
            return W_INSTRUMENT
        if n.kind == "power":
            return W_POWER
        return W_HIGH_Z

    def unit_nets(self, head: str) -> Set[str]:
        refs = set(self.units[head])
        return {name for name, t in self.touch.items() if t & refs and name in self.weight}

    def owner_refs(self, refs: Iterable[str]) -> List[str]:
        """Placeable refs plus the absorbed parts they carry."""
        rs = set(refs)
        return sorted(r for r, o in self.owner.items() if o in rs)


# ---------------------------------------------------------------------------
# evaluation of one assignment
# ---------------------------------------------------------------------------


def _fit(dmap: DesignMap, spec: BoardSpec, refs: Sequence[str], cache: Dict[frozenset, Tuple[bool, list]], *,
         loop_local: bool = True) -> Tuple[bool, list]:
    key = frozenset(refs)
    hit = cache.get(key)
    if hit is None:
        pl = place_parts(dmap, spec, refs, loop_local=loop_local)
        hit = (not pl.unplaced, pl.unplaced)
        cache[key] = hit
    return hit


def _cut(flow: _Flow, group_of: Dict[str, int]) -> Dict[str, Set[int]]:
    out: Dict[str, Set[int]] = {}
    for name, touch in flow.touch.items():
        if name not in flow.weight:
            continue
        gs = {group_of[flow.unit_of[r]] for r in touch if r in flow.unit_of}
        if len(gs) > 1:
            out[name] = gs
    return out


def _ports(flow: _Flow, group_of: Dict[str, int], cut: Dict[str, Set[int]], order_of_group: Dict[int, int]) -> Dict[int, List[dict]]:
    ports: Dict[int, List[dict]] = {}
    for name, gs in sorted(cut.items()):
        net = flow.dmap.nets[name]
        src = flow.virtual_driver.get(name, set()) if net.kind == "virtual" else flow.unit_drivers.get(name, set())
        drivers = {group_of[flow.unit_of[r]] for r in src if r in flow.unit_of}
        if name in flow.bus:
            kind = "bus"
        elif net.kind == "virtual":
            kind = "virtual"
        else:
            kind = net.kind
        if not drivers and name not in flow.inst_driven and kind != "bus":
            drivers = {min(gs, key=lambda g: order_of_group.get(g, g))}  # high-Z node: the upstream side observes
        for g in sorted(gs):
            if kind == "bus":
                direction = "bidir"
            elif name in flow.inst_driven and not drivers:
                direction = "drive"  # each side gets the instrument
            elif g in drivers:
                direction = "observe"
            else:
                direction = "drive"
            ports.setdefault(g, []).append({
                "net": name, "direction": direction, "kind": kind, "weight": flow.weight[name],
                "from": sorted(drivers - {g}) if direction == "drive" else [],
                "to": sorted(gs - {g}) if direction == "observe" else [],
            })
    return ports


def _tap_overflow(ports: List[dict], spec: BoardSpec) -> int:
    drive = sum(1 for p in ports if p["direction"] == "drive" and p["kind"] == "signal")
    observe = sum(1 for p in ports if p["direction"] == "observe" and p["kind"] == "signal")
    bus = sum(1 for p in ports if p["direction"] == "bidir")
    return max(0, drive - len(spec.awg_channels)) + max(0, observe - len(spec.scope_channels)) + bus


def _cost(flow: _Flow, spec: BoardSpec, group_of: Dict[str, int]) -> float:
    cut = _cut(flow, group_of)
    c = sum(flow.weight[n] * (len(gs) - 1) for n, gs in cut.items())
    groups = set(group_of.values())
    order = {g: min((flow.order[u] for u, gg in group_of.items() if gg == g), default=0) for g in groups}
    ports = _ports(flow, group_of, cut, order)
    c += sum(W_SIM_ONLY_PORT * _tap_overflow(ps, spec) for ps in ports.values())
    return c + W_SUBCCT * len(groups)


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


def _agglomerate(flow: _Flow, dmap: DesignMap, spec: BoardSpec, cache) -> Tuple[Dict[str, int], List[str]]:
    """Merge the most strongly connected groups first, while the merged group still fits one board."""
    heads = sorted(flow.units, key=lambda h: (flow.order[h], h))
    members: Dict[int, List[str]] = {i: [h] for i, h in enumerate(heads)}
    refs: Dict[int, List[str]] = {i: list(flow.units[h]) for i, h in enumerate(heads)}
    nets: Dict[int, Set[str]] = {i: flow.unit_nets(h) for i, h in enumerate(heads)}
    unfit = [h for h in heads if not _fit(dmap, spec, flow.units[h], cache, loop_local=flow.loop_local)[0]]
    frozen = {i for i, h in enumerate(heads) if h in unfit}
    blocked: Set[Tuple[int, int]] = set()
    while True:
        cands = []
        ids = sorted(members)
        for x, a in enumerate(ids):
            if a in frozen:
                continue
            for b in ids[x + 1:]:
                if b in frozen or (a, b) in blocked:
                    continue
                shared = nets[a] & nets[b]
                if not shared:
                    continue
                score = sum(flow.weight[n] for n in shared)
                cands.append((-score, len(refs[a]) + len(refs[b]), a, b))
        cands.sort()
        merged = False
        for _, _, a, b in cands:
            if _fit(dmap, spec, refs[a] + refs[b], cache, loop_local=flow.loop_local)[0]:
                members[a] += members.pop(b)
                refs[a] += refs.pop(b)
                nets[a] |= nets.pop(b)
                merged = True
                break
            blocked.add((a, b))
        if not merged:
            break
    group_of = {h: g for g, hs in members.items() for h in hs}
    return group_of, unfit


def _refine(flow: _Flow, dmap: DesignMap, spec: BoardSpec, group_of: Dict[str, int], cache, rounds: int = 4) -> Dict[str, int]:
    def refs_of(gid: int, go: Dict[str, int]) -> List[str]:
        return [r for h, gg in go.items() if gg == gid for r in flow.units[h]]

    best = _cost(flow, spec, group_of)
    for _ in range(rounds):
        improved = False
        # merge groups
        gids = sorted(set(group_of.values()))
        for a in gids:
            for b in gids:
                if a >= b or a not in group_of.values() or b not in group_of.values():
                    continue
                trial = {h: (a if gg == b else gg) for h, gg in group_of.items()}
                if not _fit(dmap, spec, refs_of(a, trial), cache, loop_local=flow.loop_local)[0]:
                    continue
                c = _cost(flow, spec, trial)
                if c < best - 1e-9:
                    group_of, best, improved = trial, c, True
        # move single units
        for h in sorted(group_of, key=lambda x: flow.order[x]):
            src = group_of[h]
            for dst in sorted(set(group_of.values()) | {max(group_of.values()) + 1}):
                if dst == src:
                    continue
                trial = dict(group_of)
                trial[h] = dst
                if not _fit(dmap, spec, refs_of(dst, trial), cache, loop_local=flow.loop_local)[0]:
                    continue
                c = _cost(flow, spec, trial)
                if c < best - 1e-9:
                    group_of, best, improved = trial, c, True
                    src = dst
        if not improved:
            break
    return group_of


# ---------------------------------------------------------------------------
# result
# ---------------------------------------------------------------------------


def _build(flow: _Flow, dmap: DesignMap, spec: BoardSpec, group_of: Dict[str, int], method: str, *,
           verify: bool, issues: List[ImportIssue], renumber: bool = True) -> Partition:
    # Number Sub-CCTs in signal-flow order (upstream first); manual partitions keep the user's numbers.
    gids = sorted(set(group_of.values()), key=lambda g: min(flow.order[h] for h, gg in group_of.items() if gg == g))
    renum = {g: i + 1 for i, g in enumerate(gids)} if renumber else {g: g for g in gids}
    group_of = {h: renum[g] for h, g in group_of.items()}
    cut = _cut(flow, group_of)
    order = {renum[g]: i for i, g in enumerate(gids)}
    ports = _ports(flow, group_of, cut, order)

    assign: Dict[str, int] = {}
    for h, g in group_of.items():
        for r in flow.owner_refs(flow.units[h]):
            assign[r] = g

    # attachments: instruments / sim-only parts go to every Sub-CCT that touches their nets (and,
    # transitively, the stimuli that feed those models); parasitics go to one Sub-CCT
    attached: Dict[int, List[str]] = {g: [] for g in renum.values()}
    nets_of_group: Dict[int, Set[str]] = {g: set() for g in renum.values()}
    for name, touch in flow.touch.items():
        if dmap.nets[name].kind == "ground":
            continue
        for r in touch:
            if r in flow.unit_of:
                nets_of_group[group_of[flow.unit_of[r]]].add(name)
    pending = [p for p in dmap.parts if p.ref not in assign and p.cls in _SHARED + ("PARASITIC",)]
    leaf_line = {lf.ref: lf.line for lf in dmap.flat.leaves}

    def expr_nets(ref: str) -> Set[str]:
        """Nets a behavioural source reads through v(...) in its expression."""
        out: Set[str] = set()
        for m in _VEC.finditer(leaf_line.get(ref, "")):
            for nd in (m.group(2), m.group(3)):
                if nd and nd.lower() in dmap.node_net:
                    out.add(dmap.node_net[nd.lower()])
        return out

    # a group also needs the sources its own behavioural parts read (B-sources referencing v(node))
    for h, g in group_of.items():
        for r in flow.owner_refs(flow.units[h]):
            nets_of_group[g] |= {n for n in expr_nets(r) if dmap.nets[n].kind != "ground"}
    def phys_nets(p: MappedPart) -> Set[str]:
        return {dmap.node_net[nd] for nd in p.nodes if nd in dmap.node_net
                and dmap.nets[dmap.node_net[nd]].kind not in ("ground", "virtual")}

    # An off-board model that spans several nets (a fan: supply pins and a tach output) stands in
    # once, in the Sub-CCT holding most of its nets; other Sub-CCTs get its outputs replayed.
    home: Dict[str, int] = {}
    changed = True
    while changed:
        changed = False
        for p in pending:
            pnets = {dmap.node_net[nd] for nd in p.nodes if nd in dmap.node_net} | expr_nets(p.ref)
            pnets = {n for n in pnets if dmap.nets[n].kind != "ground"}
            hits = {g: len(pnets & ns) for g, ns in nets_of_group.items() if pnets & ns}
            if not hits:
                continue
            multi = p.cls == "OFFBOARD" and len(phys_nets(p)) >= 2
            if multi:
                ph = phys_nets(p)
                score = {g: len(ph & nets_of_group[g]) for g in hits}
                g = max(score, key=lambda k: (score[k], -k))
                if home.get(p.ref) not in (None, g):
                    continue
                home[p.ref] = g
                targets = [g]
            else:
                targets = sorted(hits)
            for g in targets:
                if p.ref in attached[g]:
                    continue
                attached[g].append(p.ref)
                if not pnets <= nets_of_group[g]:
                    nets_of_group[g] |= pnets
                    changed = True
    # ESR / DCR resistors go with the capacitor or inductor they belong to (one to ground touches no
    # signal net, so the net rule above never attaches it)
    for p in dmap.parts:
        if p.cls != "PARASITIC" or not p.reason.startswith(("ESR of ", "DCR of ")):
            continue
        host = p.reason.split(" of ", 1)[1]
        for g in attached:
            mine = {r for r, gg in assign.items() if gg == g} | set(attached[g])
            if host in mine and p.ref not in attached[g]:
                attached[g].append(p.ref)
    replayed: List[dict] = []
    for ref, g0 in home.items():
        p = flow.by_ref[ref]
        for i, nd in enumerate(p.nodes):
            net = dmap.node_net.get(nd)
            if net is None or dmap.nets[net].kind in ("ground", "virtual"):
                continue
            if i >= len(p.directions) or p.directions[i] != "out":
                continue
            others = sorted(g for g, ns in nets_of_group.items() if g != g0 and net in ns)
            if not others:
                continue
            replayed.append({"net": net, "model": ref, "subccts": [g0] + others, "kind": dmap.nets[net].kind})
            for g in others:
                ports.setdefault(g, []).append({"net": net, "direction": "drive", "kind": "signal", "weight": 0.0,
                                                "from": [g0], "to": [], "model": ref})

    # A stray coupling capacitor goes to every Sub-CCT it touches, but in each its far end can sit on a
    # net none of that Sub-CCT's own parts touch (a fan's PWM switch node seen from the thermocouple
    # side), where it would float and couple nothing. Replay that net from the whole run, in
    # simulation only (no instrument, no cost), so the Δ audit compares the same circuit.
    own_nets: Dict[int, Set[str]] = {}
    for g in attached:
        own = [r for r, gg in assign.items() if gg == g] + [r for r in attached[g] if flow.by_ref[r].cls != "PARASITIC"]
        own_nets[g] = {n for r in own for n in phys_nets(flow.by_ref[r])}
    for g in sorted(attached):
        for ref in attached[g]:
            p = flow.by_ref[ref]
            if p.cls != "PARASITIC" or p.kind != "C" or not phys_nets(p) & own_nets[g]:
                continue
            for net in sorted(phys_nets(p) - own_nets[g]):
                if any(pt["net"] == net for pt in ports.get(g, [])):
                    continue
                src = {group_of[flow.unit_of[r]] for r in flow.unit_drivers.get(net, ()) if r in flow.unit_of} - {g}
                src = src or {h for h, ns in own_nets.items() if h != g and net in ns}
                if src:
                    ports.setdefault(g, []).append({"net": net, "direction": "drive", "kind": "coupling", "weight": 0.0,
                                                    "from": sorted(src), "to": [], "model": ref})

    budget = {
        "DIGITAL": len(spec.zone_bays("DIGITAL")), "ANALOG": len(spec.zone_bays("ANALOG")),
        "POWER": len(spec.zone_bays("POWER")), "awg": len(spec.awg_channels), "scope": len(spec.scope_channels),
    }
    subccts: List[SubCct] = []
    feasible = True
    for g in sorted(renum.values()):
        refs = sorted(r for r, gg in assign.items() if gg == g)
        placeable = [r for r in refs if flow.by_ref[r].cls in PLACEABLE]
        sc = SubCct(index=g, refs=refs, attached=sorted(attached[g]), ports=ports.get(g, []), loop_local=flow.loop_local)
        pl = place_parts(dmap, spec, placeable + sc.attached, boundary=sc.boundary(), loop_local=flow.loop_local)
        sc.placement = pl
        sc.unplaced = list(pl.unplaced)
        sc.fits = not pl.unplaced
        bays: Dict[str, int] = {"DIGITAL": 0, "ANALOG": 0, "POWER": 0}
        for bay in list(pl.tiles) + list(pl.spans):
            bays[spec.bays[bay].zone] = bays.get(spec.bays[bay].zone, 0) + 1
        for site in pl.sites.values():
            if site.get("type") == "blank" and site.get("bay") not in pl.tiles:
                bays[spec.bays[site["bay"]].zone] += 1
        sc.bays = bays
        # taps: which instrument each boundary port got (or SIM-ONLY)
        taps = {t["net"]: t for t in pl.taps if t.get("reason") == "boundary port"}
        for p in sc.ports:
            t = taps.get(p["net"])
            if p["direction"] == "bidir":
                p["tap"], p["sim_only"] = None, True
            elif p["kind"] in ("virtual", "coupling"):
                p["tap"], p["sim_only"] = None, True
            elif t is not None:
                p["tap"], p["sim_only"] = t["instrument"], bool(t["sim_only"])
            elif p["kind"] in ("power", "rail") and p["direction"] == "drive":
                p["tap"], p["sim_only"] = "VOUT_PWR", False
            else:
                p["tap"], p["sim_only"] = None, False
        upstream = sorted({src for p in sc.ports if p["direction"] == "drive" and p["kind"] != "coupling"
                           for src in p.get("from", [])})
        sc.upstream = upstream
        if not sc.fits:
            feasible = False
            issues.append(ImportIssue("error", f"S{g} does not fit the {spec.profile_id} board: "
                                      + "; ".join(f"{u['ref']}: {u['reason']}" for u in pl.unplaced[:6]), f"S{g}"))
        if verify and sc.fits:
            res = apply_placement(VirtualBench(spec), pl)
            sc.routing, sc.erc = res.get("routing"), res.get("erc")
            if sc.routing and not sc.routing["success"]:
                feasible = False
                issues.append(ImportIssue("error", f"S{g}: {len(sc.routing['failed'])} net(s) do not route: "
                                          + ", ".join(str(f[0]) for f in sc.routing["failed"][:6]), f"S{g}"))
            if sc.erc and not sc.erc["passed"]:
                feasible = False
                errs = sc.erc["errors"]
                msg = ", ".join((e.get("code", "") if isinstance(e, dict) else str(e)) for e in errs[:4])
                issues.append(ImportIssue("error", f"S{g}: ERC fails ({msg})", f"S{g}"))
        # a design source the board has no instrument for is simulated ideally (audit G-1)
        for t in pl.taps:
            if t.get("sim_only") and t.get("role") in ("drive", "dc") and t.get("reason") != "boundary port":
                n_awg = len(spec.awg_channels)
                issues.append(ImportIssue(
                    "warning", f"S{g}: source {t['reason']} on net '{t['net']}' gets no instrument (the {spec.profile_id} "
                    f"board has {n_awg} AWG channel(s), all taken): it is simulated as an ideal source and the "
                    "board results for that net are partly simulated.", f"S{g}"))
        sim_only = [p["net"] for p in sc.ports if p.get("sim_only") and p["kind"] not in ("virtual", "coupling")]
        if sim_only:
            issues.append(ImportIssue("warning", f"S{g}: {len(sim_only)} boundary port(s) have no free tap or cannot be "
                                      f"replayed and run SIM-ONLY: {', '.join(sim_only[:8])}", f"S{g}"))
        if sc.fits and not verify:
            pass
        subccts.append(sc)

    # cut nets
    cut_nets = [{"net": n, "weight": flow.weight[n], "subccts": sorted(gs), "kind": dmap.nets[n].kind,
                 "bus": n in flow.bus} for n, gs in sorted(cut.items())]
    cut_nets += [{"net": r["net"], "weight": 0.0, "subccts": sorted(r["subccts"]), "kind": r["kind"], "bus": False,
                  "model": r["model"]} for r in replayed if r["net"] not in cut]
    for c in cut_nets:
        if c["bus"]:
            issues.append(ImportIssue("warning", f"Bus net {c['net']} crosses Sub-CCTs {c['subccts']}; a bidirectional "
                                      "bus cannot be replayed, so it runs SIM-ONLY.", c["net"]))

    loops: List[dict] = []
    for units in flow.loops:
        gs = sorted({assign.get(r) for r in units if r in assign} - {None})  # type: ignore[arg-type]
        kept = len(gs) <= 1
        loops.append({"refs": units, "kept": kept, "subccts": gs})
        if not kept:
            feasible = False
            issues.append(ImportIssue("error", f"Feedback loop {', '.join(units[:6])} is cut across Sub-CCTs {gs}; "
                                      "keep it in one Sub-CCT.", units[0]))

    total = sum(c["weight"] * (len(c["subccts"]) - 1) for c in cut_nets) + W_SUBCCT * len(subccts) + sum(
        W_SIM_ONLY_PORT * _tap_overflow(s.ports, spec) for s in subccts)
    return Partition(profile=spec.profile_id, method=method, subccts=subccts, assign=assign, cut_nets=cut_nets,
                     loops=loops, cost=round(total, 3), feasible=feasible, verified=verify, budget=budget, issues=issues)


def partition_design(dmap: DesignMap, spec: BoardSpec, *, verify: bool = True, refine: bool = True,
                     loop_local: bool = True) -> Partition:
    """Propose Sub-CCTs for the whole design on the board profile ``spec``."""
    flow = _Flow(dmap, loop_local=loop_local)
    cache: Dict[frozenset, Tuple[bool, list]] = {}
    issues: List[ImportIssue] = []
    if not flow.placeable:
        return Partition(profile=spec.profile_id, method="auto", subccts=[], assign={}, feasible=False,
                         issues=[ImportIssue("error", "Nothing to partition: no part of the design needs a bay.")])
    group_of, unfit = _agglomerate(flow, dmap, spec, cache)
    for head in unfit:
        refs = flow.units[head]
        _, why = _fit(dmap, spec, refs, cache, loop_local=flow.loop_local)
        what = "Feedback loop" if len(refs) > 1 else "Part"
        issues.append(ImportIssue(
            "error", f"{what} {', '.join(refs[:8])} does not fit one {spec.profile_id} board on its own: "
            + "; ".join(f"{u['ref']}: {u['reason']}" for u in why[:4]), head))
    if refine and not unfit:
        group_of = _refine(flow, dmap, spec, group_of, cache)
    return _build(flow, dmap, spec, group_of, "auto", verify=verify, issues=issues)


def check_partition(dmap: DesignMap, spec: BoardSpec, assign: Dict[str, int], *, verify: bool = True,
                    moved: Iterable[str] = (), loop_local: bool = True) -> Partition:
    """Re-check a manual (per-part) assignment against the same constraints.

    A feedback loop, Kelvin pair or RC filter moves as one: if ``moved`` names a part of it, the
    whole group follows that part; otherwise it stays where its first part is.
    """
    flow = _Flow(dmap, loop_local=loop_local)
    issues: List[ImportIssue] = []
    group_of: Dict[str, int] = {}
    unassigned: List[str] = []
    moved_set = set(moved)
    for ref in sorted(flow.placeable, key=lambda r: r not in moved_set):
        g = assign.get(ref)
        if g is None:
            unassigned.append(ref)
            continue
        group_of.setdefault(flow.unit_of[ref], int(g))
    split_loops = []
    for units in flow.loops:
        gs = {int(assign[r]) for r in units if r in assign}
        if len(gs) > 1:
            split_loops.append((units, sorted(gs)))
    if unassigned:
        nxt = max(list(assign.values()) + [0]) + 1
        for ref in unassigned:
            group_of.setdefault(flow.unit_of[ref], nxt)
        issues.append(ImportIssue("warning", f"{len(unassigned)} part(s) had no Sub-CCT and were put in a new one: "
                                  + ", ".join(unassigned[:8])))
    part = _build(flow, dmap, spec, group_of, "manual", verify=verify, issues=issues, renumber=False)
    for units, gs in split_loops:
        part.issues.append(ImportIssue("warning", f"Feedback loop {', '.join(units[:6])} cannot be split; it moved "
                                       f"together to S{part.assign.get(units[0])}.", units[0]))
    return part
