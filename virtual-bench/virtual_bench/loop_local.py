"""Loop-local passives and the ICs that need them (ADR-003 §1, §4b).

A passive is *loop-local* when it sits inside an amplifier's feedback loop or sets its gain: on the
board it has to stay next to the amplifier (on a loop cell or blade on the IC tile), because the
matrix adds about ``65 Ohm`` per switch and ``~110 pF`` per routed node, which pulls the gain of a
small gain resistor and can make the loop oscillate (ADR-003, dual-fan INA).

``find_loop_groups(dmap)`` returns one :class:`LoopGroup` per amplifier cluster:

1. **Seeds.** Every plain passive on an op-amp's inverting input (``Rf``, ``Cf``, ``Rg``, ``Rin``)
   is loop-local. A passive that joins two op-amps' loop nodes (the ``RG`` between the two input
   stages of a 3-op-amp INA, the ``RD1`` from one stage's output to the next stage's ``IN-``)
   puts both amplifiers in one group.
2. **Growth.** A passive from a group amplifier's output or ``IN-`` to another of the group's
   amplifier pins is loop-local too (an INA's ``RD3`` into the difference stage's ``IN+``), and so
   is a passive on a node where every other part is already in the group (``RD4`` to ``REF``).
   Input filters between two ``IN+`` pins and anti-alias filters after an output are not.
3. **Ports.** The nets a group shares with the rest of the design are its pins on the bay
   (``IN+``, ``IN-``, ``REF``, ``OUT``...); every other node stays on the tile.

Each group is one *project tile* (ADR-003 §4b): a universal IC tile of the right header class
plus one preset loop cell or one blade, assembled once by the user and registered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .design_map import DesignMap, MappedPart
from .spec import TILE_LIBRARY

__all__ = ["LoopGroup", "find_loop_groups", "loop_local_refs", "matrix_sensitive", "MATRIX_ROUTE_OHMS",
           "base_tile_for", "PROJECT_PIN_ORDER_OUT", "PROJECT_PIN_ORDER_IN"]

#: Series resistance of a two-switch ABUS route (ADR-003 §1).
MATRIX_ROUTE_OHMS = 130.0
#: A ratio-setting resistor below this many times the route resistance is matrix-sensitive.
MATRIX_RATIO = 100.0
#: Bay pins a project tile uses for its outputs (HV_ABUS-capable first) and for everything else.
PROJECT_PIN_ORDER_OUT = (6, 1, 7)
PROJECT_PIN_ORDER_IN = (3, 2, 5, 4, 8)
#: Parts below this value go on the layer nearest the IC (ADR-003 §4b: error comes from series R in
#: front of small resistors).
LOW_VALUE_OHMS = 1000.0
#: A preset cell on a 1U tile holds about this many 0603 parts; more goes on a blade.
PRESET_CELL_MAX_PARTS = 8

#: Universal IC tiles per op-amp family and channel count.
_FAMILY_TILES: Dict[str, Sequence[Tuple[int, str]]] = {
    "OPA172": ((1, "OPA172_OPAMP"), (2, "OPA2172_DUAL"), (4, "OPA4172_QUAD")),
    "LM358": ((2, "LM358_DUAL_OPAMP"),),
}
_TILE_FAMILY = {"OPA172_OPAMP": "OPA172", "OPA2172_DUAL": "OPA172", "OPA4172_QUAD": "OPA172",
                "LM358_DUAL_OPAMP": "LM358"}

_NO_ROUTE_KINDS = ("ground", "rail")


@dataclass
class LoopGroup:
    """Amplifiers and their loop-local passives: one project tile."""

    key: str
    amps: List[str]
    passives: List[str]
    family: str
    base_tile: Optional[str]
    header_class: str
    topology: str
    board: str  # preset_cell | blade
    #: Nets the group shares with the rest of the design, in pin order: (net, role) role in|out|ref|io
    ports: List[Tuple[str, str]] = field(default_factory=list)
    #: Bay pin per port net
    pins: Dict[str, int] = field(default_factory=dict)
    internal_nets: List[str] = field(default_factory=list)
    #: Passive ref -> layer (0 = nearest the IC) on a stacked cell, or position group on a blade
    layers: Dict[str, int] = field(default_factory=dict)
    feasible: bool = True
    reason: str = ""

    def label(self) -> str:
        return f"{self.key} ({self.topology.replace('_', ' ')})"

    def to_dict(self) -> dict:
        return {
            "key": self.key, "amps": list(self.amps), "passives": list(self.passives), "family": self.family,
            "base_tile": self.base_tile, "header_class": self.header_class, "topology": self.topology,
            "board": self.board, "ports": [list(p) for p in self.ports], "pins": dict(self.pins),
            "internal_nets": list(self.internal_nets), "layers": dict(self.layers), "feasible": self.feasible,
            "reason": self.reason,
        }


def _fn_net(dmap: DesignMap, p: MappedPart, fn: str) -> Optional[str]:
    if not p.assignment:
        return None
    for i, f in enumerate(p.assignment.functions):
        if f == fn and i < len(p.nodes):
            return dmap.node_net[p.nodes[i]]
    return None


def _is_opamp(p: MappedPart) -> bool:
    return (p.cls == "TILE" and bool(p.tile) and TILE_LIBRARY[p.tile].header_class.startswith("OPAMP")  # type: ignore[index]
            and p.assignment is not None and "IN_NEG" in p.assignment.functions and "OUT" in p.assignment.functions)


def base_tile_for(family: str, channels: int) -> Optional[str]:
    for n, tile in _FAMILY_TILES.get(family, ()):
        if channels <= n:
            return tile
    return None


def find_loop_groups(dmap: DesignMap, refs: Optional[Sequence[str]] = None) -> List[LoopGroup]:
    """Loop groups among ``refs`` (default: the whole design)."""
    sel = set(refs) if refs is not None else None
    parts = [p for p in dmap.parts if sel is None or p.ref in sel]
    by_ref = {p.ref: p for p in dmap.parts}
    amps = [p for p in parts if _is_opamp(p)]
    if not amps:
        return []
    nets = dmap.nets

    def routable(net: Optional[str]) -> bool:
        return net is not None and nets[net].kind not in _NO_ROUTE_KINDS

    inn: Dict[str, str] = {}
    out: Dict[str, str] = {}
    inp: Dict[str, str] = {}
    for a in amps:
        n_inn, n_out, n_inp = _fn_net(dmap, a, "IN_NEG"), _fn_net(dmap, a, "OUT"), _fn_net(dmap, a, "IN_POS")
        if n_inn:
            inn[a.ref] = n_inn
        if n_out:
            out[a.ref] = n_out
        if n_inp:
            inp[a.ref] = n_inp
    passives = [p for p in parts if p.cls == "PASSIVE" and len(p.nodes) == 2 and not p.override]
    pnets = {p.ref: (dmap.node_net[p.nodes[0]], dmap.node_net[p.nodes[1]]) for p in passives}

    # union-find over amps and passives
    parent: Dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    loop_node: Dict[str, Set[str]] = {}  # net -> amps whose OUT or IN- it is (a non-follower loop)
    amp_pin: Dict[str, Set[str]] = {}  # net -> amps with any signal pin on it
    for a in amps:
        follower = inn.get(a.ref) == out.get(a.ref)
        for n in (inn.get(a.ref), out.get(a.ref)):
            if n and routable(n) and not follower:
                loop_node.setdefault(n, set()).add(a.ref)
        for n in (inn.get(a.ref), out.get(a.ref), inp.get(a.ref)):
            if n and routable(n):
                amp_pin.setdefault(n, set()).add(a.ref)
        find(a.ref)

    ll: Set[str] = set()
    # 1. seeds: passives on an inverting input
    for p in passives:
        a_n, b_n = pnets[p.ref]
        hit = [x for n in (a_n, b_n) for x in loop_node.get(n, ()) if inn.get(x) == n]
        if not hit:
            continue
        ll.add(p.ref)
        for n in (a_n, b_n):
            for x in loop_node.get(n, ()):
                union(p.ref, x)

    # 2. growth until nothing changes
    def members_of(root: str) -> Set[str]:
        return {x for x in list(parent) if find(x) == root}

    out_net_set = set(out.values())
    changed = True
    while changed:
        changed = False
        for p in passives:
            if p.ref in ll:
                continue
            a_n, b_n = pnets[p.ref]
            # (a) from a group amp's loop node to another pin of an amp in the same group
            for n1, n2 in ((a_n, b_n), (b_n, a_n)):
                for x in loop_node.get(n1, ()):
                    if ll.intersection(q for q in members_of(find(x)) if q in pnets) and any(
                            find(y) == find(x) for y in amp_pin.get(n2, ())):
                        ll.add(p.ref)
                        union(p.ref, x)
                        changed = True
                        break
                if p.ref in ll:
                    break
            if p.ref in ll:
                continue
            # (b) on a node where every other part already belongs to one group (not an amplifier
            # output: what hangs off an output is the next stage, an anti-alias filter for example)
            for n in (a_n, b_n):
                if not routable(n) or n in out_net_set:
                    continue
                others = [r for r, _i in nets[n].pins if r != p.ref]
                roots = set()
                ok = bool(others)
                for r in others:
                    q = by_ref.get(r)
                    if q is None or q.cls == "PARASITIC":
                        continue
                    if r in ll or r in inn:
                        roots.add(find(r))
                    else:
                        ok = False
                        break
                if ok and len(roots) == 1 and any(r in ll for r in others):
                    ll.add(p.ref)
                    union(p.ref, roots.pop())
                    changed = True
                    break

    # 3. groups with at least one loop-local passive
    groups: Dict[str, List[str]] = {}
    for x in parent:
        groups.setdefault(find(x), []).append(x)
    out_groups: List[LoopGroup] = []
    for _root, members in sorted(groups.items()):
        g_amps = sorted(m for m in members if m in inn)
        g_pass = sorted(m for m in members if m in ll)
        if not g_pass or not g_amps:
            continue
        out_groups.append(_describe(dmap, g_amps, g_pass, inn, out, inp))
    return out_groups


def _describe(dmap: DesignMap, amps: List[str], pas: List[str], inn: Dict[str, str], out: Dict[str, str],
              inp: Dict[str, str]) -> LoopGroup:
    by_ref = {p.ref: p for p in dmap.parts}
    nets = dmap.nets
    member = set(amps) | set(pas)
    tops = {by_ref[r].top_ref for r in member}
    key = tops.pop() if len(tops) == 1 else amps[0]
    if key in amps and len(amps) == 1 and by_ref[key].top_ref != key:
        key = by_ref[key].top_ref
    families = {_TILE_FAMILY.get(by_ref[a].tile or "", by_ref[a].tile or "?") for a in amps}
    family = families.pop() if len(families) == 1 else "mixed"
    base = base_tile_for(family, len(amps)) if family != "mixed" else None
    header = TILE_LIBRARY[base].header_class if base else ""

    # nets of the group: signal nets of the amps and both ends of every loop passive
    touched: List[str] = []
    for a in amps:
        for n in (inp.get(a), inn.get(a), out.get(a)):
            if n and n not in touched:
                touched.append(n)
    for r in pas:
        for nd in by_ref[r].nodes:
            n = dmap.node_net[nd]
            if n not in touched:
                touched.append(n)
    ports: List[Tuple[str, str]] = []
    internal: List[str] = []
    out_nets = {out[a] for a in amps if a in out}
    in_nets = {inp[a] for a in amps if a in inp} | {inn[a] for a in amps if a in inn}
    for n in touched:
        if nets[n].kind in _NO_ROUTE_KINDS:
            continue
        outside = [r for r, _i in nets[n].pins if r not in member and by_ref[r].cls != "PARASITIC"]
        if not outside:
            internal.append(n)
            continue
        role = "out" if n in out_nets else ("in" if n in in_nets else "ref")
        ports.append((n, role))
    amp_order = {n: k for k, a in enumerate(amps) for n in (inp.get(a), inn.get(a)) if n}
    ports.sort(key=lambda pr: ({"in": 0, "ref": 1, "io": 2, "out": 3}[pr[1]], amp_order.get(pr[0], 99), pr[0]))
    pins: Dict[str, int] = {}
    outs = list(PROJECT_PIN_ORDER_OUT)
    ins = list(PROJECT_PIN_ORDER_IN)
    feasible, reason = True, ""
    for n, role in ports:
        pool = outs if role == "out" else ins
        if not pool:
            pool = ins if role == "out" else outs
        if not pool:
            feasible, reason = False, f"{len(ports)} nets leave the loop; a 1U tile has 8 bay pins"
            break
        pins[n] = pool.pop(0)
    if base is None:
        feasible = False
        reason = reason or ("the loop uses op-amps of different families" if family == "mixed"
                            else f"no universal tile holds {len(amps)} {family} op-amps")

    topology = _topology(dmap, amps, pas, inn, out, inp)
    board = "preset_cell" if topology != "custom" and len(pas) <= PRESET_CELL_MAX_PARTS else "blade"
    layers: Dict[str, int] = {}
    for r in pas:
        p = by_ref[r]
        low = p.kind == "R" and p.value is not None and p.value < LOW_VALUE_OHMS
        layers[r] = 0 if (low or board == "preset_cell") else 1
    return LoopGroup(key=key, amps=amps, passives=pas, family=family, base_tile=base, header_class=header,
                     topology=topology, board=board, ports=ports, pins=pins, internal_nets=internal, layers=layers,
                     feasible=feasible, reason=reason)


def _topology(dmap: DesignMap, amps: List[str], pas: List[str], inn: Dict[str, str], out: Dict[str, str],
              inp: Dict[str, str]) -> str:
    by_ref = {p.ref: p for p in dmap.parts}
    nets = dmap.nets

    def ends(r: str) -> Tuple[str, str]:
        p = by_ref[r]
        return dmap.node_net[p.nodes[0]], dmap.node_net[p.nodes[1]]

    if len(amps) == 3 and len(pas) == 7:
        stage1 = [a for a in amps if any(set(ends(r)) == {inn[a], inn[b]} for r in pas for b in amps if b != a)]
        if len(stage1) == 2:
            return "ina_3oa"
    if len(amps) != 1:
        return "custom"
    a = amps[0]
    n_inn, n_out, n_inp = inn.get(a), out.get(a), inp.get(a)
    fb = [r for r in pas if set(ends(r)) == {n_inn, n_out}]
    to_gnd = [r for r in pas if n_inn in ends(r) and any(nets[n].kind == "ground" for n in ends(r))]
    rin = [r for r in pas if n_inn in ends(r) and r not in fb and r not in to_gnd]
    fb_r = [r for r in fb if by_ref[r].kind == "R"]
    fb_c = [r for r in fb if by_ref[r].kind == "C"]
    inp_gnd = n_inp is not None and nets[n_inp].kind == "ground"
    if fb and len(fb) == len(pas) and inp_gnd:
        return "tia" if fb_r else "integrator"
    if fb_r and to_gnd and not rin and len(fb) + len(to_gnd) == len(pas):
        return "non_inverting"
    if fb and rin and not to_gnd and len(fb) + len(rin) == len(pas):
        return "integrator" if (fb_c and not fb_r) else "inverting"
    return "custom"


def loop_local_refs(groups: Sequence[LoopGroup]) -> Set[str]:
    return {r for g in groups for r in g.passives}


def matrix_sensitive(dmap: DesignMap, refs: Sequence[str], loop_refs: Set[str]) -> Dict[str, str]:
    """Non-loop resistors that set a ratio and are small next to a matrix route (ADR-003 §1).

    Returns ref -> the node it shares with another resistor (the divider tap)."""
    by_ref = {p.ref: p for p in dmap.parts}
    sel = set(refs)
    out: Dict[str, str] = {}
    limit = MATRIX_RATIO * MATRIX_ROUTE_OHMS
    for r in refs:
        p = by_ref.get(r)
        if p is None or p.cls != "PASSIVE" or p.kind != "R" or r in loop_refs or p.value is None or len(p.nodes) != 2:
            continue
        if p.value >= limit:
            continue
        for nd in p.nodes:
            n = dmap.node_net[nd]
            if dmap.nets[n].kind in _NO_ROUTE_KINDS:
                continue
            other_r = [q for q, _i in dmap.nets[n].pins if q != r and q in sel and by_ref[q].cls == "PASSIVE"
                       and by_ref[q].kind == "R" and q not in loop_refs]
            if other_r:
                out[r] = n
                break
    return out
