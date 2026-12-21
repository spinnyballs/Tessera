"""Place mapped design parts on one board and wire their nets (ADR-002 stages 2 and 4).

``place_parts(dmap, spec, refs)`` assigns tiles to bays (2U tiles take a bay and its span
partner, the two LM358 op-amps share one tile), plain R/C to the RC banks when the value is
one of the bank's decades and to passive tiles otherwise (grounded ones to a PT-G4 in a spare bay,
so they return on its GND pad, not through the matrix), reserves a bay for each part that
still needs a blank tile, sets the bay rails from the design's supply nets, and turns every
electrical net into a ``LogicalNet`` through the tile pin maps. Parts the bench does not hold
(sources, off-board sensors and loads, and nets that leave the selection) land on instrument
taps: AWG or SMU to drive, scope to observe, E-load for power loads. Taps beyond the board
profile's budget are marked ``SIM-ONLY``.

Everything comes from the board profile (``BoardSpec``): bay names, zones, 2U partners, RC banks
and instrument channels. Nothing here assumes 8 bays.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .design_ir import ImportIssue
from .design_map import DesignMap, ENet, MappedPart
from .loop_local import LoopGroup, find_loop_groups, matrix_sensitive
from .pin_maps import TILE_PIN_MAPS
from .project_tiles import ProjectTileRecord, latest_record, project_tile_def
from .spec import TILE_LIBRARY, ZONE_VOLTAGE_LIMITS, BoardSpec

__all__ = ["Placement", "place_parts", "BoundaryPort", "apply_placement"]

#: THT passive tile range (ADR-003 §2); outside it Studio suggests an SMT tile.
_THT_RANGE = {"R": (10.0, 10e6), "C": (100e-12, 100e-6)}
#: Most parts on one PT-S4 strap tile.
_S4_POSITIONS = 4


@dataclass
class BoundaryPort:
    """A net that leaves the selection: ``drive`` (replayed in) or ``observe`` (measured out)."""

    net: str
    direction: str  # drive | observe
    kind: str = "signal"  # signal | power | digital | virtual


@dataclass
class Placement:
    profile: str
    parts: List[str] = field(default_factory=list)
    tiles: Dict[str, str] = field(default_factory=dict)  # bay -> part_id (primary bay of 2U tiles)
    spans: Dict[str, str] = field(default_factory=dict)  # partner bay -> primary bay
    sites: Dict[str, dict] = field(default_factory=dict)  # part ref -> where it went
    rails: Dict[str, Dict[str, float]] = field(default_factory=dict)
    nets: List[dict] = field(default_factory=list)  # LogicalNet dicts + "design_net"
    taps: List[dict] = field(default_factory=list)
    unplaced: List[dict] = field(default_factory=list)
    sim_links: List[dict] = field(default_factory=list)
    issues: List[ImportIssue] = field(default_factory=list)
    #: ADR-003 project tiles: group key -> {part_id, bay, status, pins: {net: bay pin}, amps, passives}
    project_tiles: Dict[str, dict] = field(default_factory=dict)

    def bays_used(self) -> Dict[str, int]:
        out = {"DIGITAL": 0, "ANALOG": 0, "POWER": 0}
        return out

    def to_dict(self) -> dict:
        return {
            "profile": self.profile,
            "parts": list(self.parts),
            "tiles": dict(self.tiles),
            "spans": dict(self.spans),
            "sites": dict(self.sites),
            "rails": {b: dict(r) for b, r in self.rails.items()},
            "nets": [dict(n) for n in self.nets],
            "taps": [dict(t) for t in self.taps],
            "unplaced": list(self.unplaced),
            "sim_links": list(self.sim_links),
            "issues": [i.to_dict() for i in self.issues],
            "project_tiles": {k: dict(v) for k, v in self.project_tiles.items()},
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Placement":
        return cls(
            profile=d.get("profile", ""),
            parts=list(d.get("parts", [])),
            tiles=dict(d.get("tiles", {})),
            spans=dict(d.get("spans", {})),
            sites=dict(d.get("sites", {})),
            rails={b: dict(r) for b, r in d.get("rails", {}).items()},
            nets=[dict(n) for n in d.get("nets", [])],
            taps=[dict(t) for t in d.get("taps", [])],
            unplaced=list(d.get("unplaced", [])),
            sim_links=list(d.get("sim_links", [])),
            issues=[ImportIssue(**i) for i in d.get("issues", [])],
            project_tiles={k: dict(v) for k, v in d.get("project_tiles", {}).items()},
        )


def _near(x: float, target: float, tol: float = 0.01) -> bool:
    return target != 0 and abs(x - target) <= tol * abs(target)


class _Bays:
    def __init__(self, spec: BoardSpec) -> None:
        self.spec = spec
        self.used: Set[str] = set()

    def _module_key(self, bid: str, score: Optional[Dict[int, float]]) -> Tuple[float, int]:
        """Hierarchical boards (ADR-004): best-connected module first, then fill modules in order."""
        if not self.spec.hierarchical:
            return (0.0, 0)
        m = self.spec.bays[bid].module
        return (-(score or {}).get(m, 0.0), m)

    def take(self, zone: str, footprint: int,
             score: Optional[Dict[int, float]] = None) -> Optional[Tuple[str, Optional[str]]]:
        order = sorted(self.spec.zone_bays(zone), key=lambda b: (self._module_key(b, score), int(b[1:])))  # type: ignore[arg-type]
        for bid in order:
            if bid in self.used:
                continue
            if footprint >= 2:
                partner = self.spec.bays[bid].span_2u_partner
                if not partner or partner in self.used:
                    continue
                # primary is the lower-numbered bay of the pair
                if int(partner[1:]) < int(bid[1:]):
                    continue
                self.used.update({bid, partner})
                return bid, partner
            self.used.add(bid)
            return bid, None
        return None

    def take_single_prefer_unpaired(self, zone: str, score: Optional[Dict[int, float]] = None,
                                    hold_pairs: int = 0) -> Optional[str]:
        """1U parts go to bays without a free 2U partner first, keeping pairs for 2U tiles.

        Hierarchical boards (ADR-004): the module sharing the most nets with the part (``score``)
        comes first, then modules fill in order, so nets stay on the module's local lanes and only
        what does not fit crosses on the global lanes.

        ``hold_pairs``: free partner pairs still owed to converter pairs; a single part leaves that
        many whole, as long as any other bay is free.
        """
        ids = [b for b in self.spec.zone_bays(zone) if b not in self.used]  # type: ignore[arg-type]
        if hold_pairs > 0:
            whole = [b for b in ids if self.spec.bays[b].span_2u_partner in ids]
            if len(whole) // 2 <= hold_pairs:
                ids = [b for b in ids if b not in whole] or ids
        ids.sort(key=lambda b: (self._module_key(b, score),
                                self.spec.bays[b].span_2u_partner is not None
                                and self.spec.bays[b].span_2u_partner not in self.used, int(b[1:])))
        if not ids:
            return None
        self.used.add(ids[0])
        return ids[0]


def _power_pin_nets(dmap: DesignMap, pid: str, ps: Sequence[MappedPart]) -> Dict[int, str]:
    """Tile pin -> design net of a catalog power tile, before it has a bay."""
    out: Dict[int, str] = {}
    pins = TILE_PIN_MAPS.get(pid)
    if pins is None:
        return out
    for p in ps:
        for i, fn in enumerate(p.assignment.functions if p.assignment else ()):
            f = pins.fn(fn) if fn else None
            if f is not None and f.target[0] == "pin" and i < len(p.nodes):
                out[int(f.target[1])] = dmap.node_net[p.nodes[i]]
        own = {dmap.node_net[n] for n in p.nodes}
        for q in dmap.parts:  # a feedback divider on the tile reaches its far net through a link pin
            if q.absorbed_by != p.ref or not q.reason.startswith("link:"):
                continue
            f = pins.fn(q.reason.split(":", 2)[1])
            far = [n for n in (dmap.node_net[x] for x in q.nodes) if n not in own and dmap.nets[n].kind != "ground"]
            if f is not None and f.target[0] == "pin" and far:
                out.setdefault(int(f.target[1]), far[0])
    return out


def _converter_mates(dmap: DesignMap, spec: BoardSpec, instances: Sequence[Tuple[str, List[MappedPart]]]) -> Dict[int, int]:
    """Power tiles that belong in partner bays: instance index -> its mate's index.

    The power matrix joins partner bays directly (docs/hardware/power-relay-study.md). A sense pin
    (P4) reads *only* the partner's P2, so a converter that senses its output has to sit beside the
    tile that makes it: those pairs come first. A stage whose output feeds only the next stage's input
    (a buck and its inductor) gains the partner link, which keeps the switch node off the shared buses.
    """
    pm = spec.power_matrix
    idx = [i for i, (pid, _) in enumerate(instances)
           if TILE_LIBRARY[pid].preferred_zone == "POWER" and TILE_LIBRARY[pid].footprint_u == 1]
    nets = {i: _power_pin_nets(dmap, *instances[i]) for i in idx}

    def joins(rule: Optional[Tuple[int, int]], a: int, b: int) -> int:
        return int(rule is not None and nets[a].get(rule[0]) is not None and nets[a].get(rule[0]) == nets[b].get(rule[1]))

    scored = []
    for x, a in enumerate(idx):
        for b in idx[x + 1:]:
            score = 10 * (joins(pm.sense, a, b) + joins(pm.sense, b, a)) + joins(pm.link, a, b) + joins(pm.link, b, a)
            if score:
                scored.append((-score, a, b))
    mates: Dict[int, int] = {}
    for _, a, b in sorted(scored):
        if a not in mates and b not in mates:
            mates[a], mates[b] = b, a
    return mates


def _refine_modules(spec: BoardSpec, pl: Placement, nets_of: Dict[str, Set[str]], max_rounds: int = 40,
                    keep: Iterable[str] = ()) -> None:
    """Swap the contents of 1U bays between modules while that cuts fewer signal nets (ADR-004).

    Greedy placement fills modules in order; this pass moves tiles so connected parts share a
    module and its local lanes. Bays of a 2U span and blank reservations stay put; ``keep`` (converter pairs in
    partner bays) only moves as a whole pair, both bays at once. Cost: for every
    signal net, the number of modules it touches minus one (instrument taps are global anyway).
    """
    fixed = set(pl.spans) | set(pl.spans.values())
    fixed |= {s["bay"] for s in pl.sites.values() if s.get("type") == "blank" and s.get("bay")}
    net_refs: Dict[str, List[str]] = {}
    for r, ns in nets_of.items():
        for n in ns:
            net_refs.setdefault(n, []).append(r)
    net_refs = {n: rs for n, rs in net_refs.items() if len(rs) > 1}

    def mod(r: str, bay_map: Dict[str, str]) -> Optional[int]:
        site = pl.sites[r]
        if site.get("bay") in spec.bays:
            return spec.bays[bay_map.get(site["bay"], site["bay"])].module
        if site.get("rc"):
            return spec.node_module(site["rc"])
        return None

    def cost(bay_map: Dict[str, str], nets: Iterable[str]) -> int:
        total = 0
        for n in nets:
            ms = {mod(r, bay_map) for r in net_refs[n]} - {None}
            total += max(0, len(ms) - 1)
        return total

    refs_on: Dict[str, List[str]] = {}
    for r, site in pl.sites.items():
        if site.get("bay") in spec.bays:
            refs_on.setdefault(site["bay"], []).append(r)
    keep = set(keep)
    # What moves together: single bays, and partner pairs where a converter pair may sit on either side.
    units: List[Tuple[str, ...]] = [(b,) for b in spec.bays if b not in fixed and b not in keep]
    if keep:
        for b in spec.bays:
            mate = spec.bays[b].span_2u_partner
            if spec.bays[b].zone == "POWER" and mate and int(b[1:]) < int(mate[1:]) and not {b, mate} & fixed:
                units.append((b, mate))
    for _ in range(max_rounds):
        best: Tuple[int, Optional[Tuple[Tuple[str, ...], Tuple[str, ...]]]] = (0, None)
        for i, ua in enumerate(units):
            for ub in units[i + 1:]:
                a, b = spec.bays[ua[0]], spec.bays[ub[0]]
                if len(ua) != len(ub) or a.zone != b.zone or a.module == b.module:
                    continue
                refs = [r for x in ua + ub for r in refs_on.get(x, [])]
                touched = {n for r in refs for n in nets_of.get(r, ()) if n in net_refs}
                if not touched:
                    continue
                gain = cost({}, touched) - cost({**dict(zip(ua, ub)), **dict(zip(ub, ua))}, touched)
                if gain > best[0]:
                    best = (gain, (ua, ub))
        if best[1] is None:
            break
        for x, y in zip(*best[1]):
            _swap_bays(pl, x, y)
            refs_on[x], refs_on[y] = refs_on.get(y, []), refs_on.get(x, [])


def _swap_bays(pl: Placement, a: str, b: str) -> None:
    """Exchange everything seated in bays ``a`` and ``b`` (tiles, sites, rails, project tiles)."""
    sw = {a: b, b: a}
    pl.tiles = {sw.get(k, k): v for k, v in pl.tiles.items()}
    pl.rails = {sw.get(k, k): v for k, v in pl.rails.items()}
    for site in pl.sites.values():
        if site.get("bay") in sw:
            site["bay"] = sw[site["bay"]]
    for rec in pl.project_tiles.values():
        if rec.get("bay") in sw:
            rec["bay"] = sw[rec["bay"]]
    for iss in pl.issues:
        if f"in bay {a} " in iss.message or f"in bay {b} " in iss.message:
            iss.message = (iss.message.replace(f"in bay {a} ", "in bay \0 ").replace(f"in bay {b} ", f"in bay {a} ")
                           .replace("in bay \0 ", f"in bay {b} "))


def place_parts(
    dmap: DesignMap,
    spec: BoardSpec,
    refs: Optional[Iterable[str]] = None,
    *,
    boundary: Sequence[BoundaryPort] = (),
    use_rc_banks: bool = True,
    loop_local: bool = True,
    project_tiles: Optional[Dict[str, ProjectTileRecord]] = None,
) -> Placement:
    """Place the parts ``refs`` (default: every part that needs a bay) and wire their nets.

    ``loop_local`` (ADR-003): each amplifier loop becomes one project tile (the universal IC tile
    plus a loop cell or blade carrying its loop-local passives), so no loop part crosses the matrix.
    ``project_tiles``: registered records by tile ID (default: the open project's, see
    :func:`virtual_bench.project_tiles.set_records`); a loop without one gets a *planned* tile.
    """
    parts = dmap.parts
    by_ref = {p.ref: p for p in parts}
    selected: List[MappedPart] = (
        [by_ref[r] for r in refs if r in by_ref] if refs is not None else list(parts)
    )
    sel_refs = {p.ref for p in selected}
    boundary_nets = {b.net for b in boundary}
    pl = Placement(profile=spec.profile_id, parts=sorted(sel_refs))
    bays = _Bays(spec)

    # ------------------------------------------------------------------ loop groups (ADR-003)
    loop_groups: List[LoopGroup] = []
    in_loop: Set[str] = set()
    if loop_local:
        for g in find_loop_groups(dmap, sorted(sel_refs)):
            if not g.feasible:
                for r in g.passives:
                    pl.issues.append(ImportIssue(
                        "warning", f"LOOP_PASSIVE_ROUTED: {r} is inside the {g.key} feedback loop but goes through the "
                        f"matrix ({g.reason}); expect gain error and possible oscillation on the board.", r))
                continue
            loop_groups.append(g)
            in_loop.update(g.amps)
            in_loop.update(g.passives)
    else:
        for g in find_loop_groups(dmap, sorted(sel_refs)):
            for r in g.passives:
                pl.issues.append(ImportIssue(
                    "warning", f"LOOP_PASSIVE_ROUTED: {r} is inside the {g.key} feedback loop but goes through the "
                    "matrix (project tiles are off); expect gain error and possible oscillation on the board.", r))

    # ------------------------------------------------------------------ tiles
    tiles = [p for p in selected if p.cls == "TILE" and p.tile]
    groups: Dict[str, List[MappedPart]] = {}
    for p in tiles:
        if p.ref in in_loop:
            continue
        groups.setdefault(p.tile, []).append(p)  # type: ignore[arg-type]
    instances: List[Tuple[str, List[MappedPart]]] = []
    for pid, ps in groups.items():
        nch = max(1, len(TILE_PIN_MAPS[pid].channels))
        ps = sorted(ps, key=lambda p: (p.top_ref, p.ref))
        for i in range(0, len(ps), nch):
            instances.append((pid, ps[i:i + nch]))
    project_ids: Dict[str, str] = {}
    for g in loop_groups:
        rec = latest_record(g, project_tiles)
        tdef = project_tile_def(dmap, g, rec)
        project_ids[g.key] = tdef.part_id
        instances.append((tdef.part_id, [by_ref[a] for a in g.amps]))
    group_of_pid = {pid: g for g in loop_groups for pid in [project_ids[g.key]]}
    instances.sort(key=lambda it: (-TILE_LIBRARY[it[0]].footprint_u, it[1][0].ref))

    # Hierarchical boards (ADR-004): score each module by the signal nets it already holds, so
    # connected parts land in one module and share its local lanes.
    def _signal_nets(refs: Iterable[str]) -> Set[str]:
        out: Set[str] = set()
        for r in refs:
            q = by_ref.get(r)
            for nd in (q.nodes if q else []):
                n = dmap.node_net.get(nd)
                if n is not None and dmap.nets[n].kind not in ("ground", "rail", "power"):
                    out.add(n)
        return out

    def _site_module(site: dict) -> Optional[int]:
        if site.get("bay") in spec.bays:
            return spec.bays[site["bay"]].module
        if site.get("rc"):
            return spec.node_module(site["rc"])
        return None

    def module_score(nets: Set[str]) -> Optional[Dict[int, float]]:
        if not spec.hierarchical or not nets:
            return None
        score: Dict[int, float] = {}
        for r, site in pl.sites.items():
            m = _site_module(site)
            if m is not None:
                shared = len(nets & _signal_nets([r]))
                if shared:
                    score[m] = score.get(m, 0.0) + shared
        return score

    def _inst_nets(ps: List[MappedPart], pid: str) -> Set[str]:
        g = group_of_pid.get(pid)
        return _signal_nets([p.ref for p in ps] + (list(g.passives) if g is not None else []))

    mates = _converter_mates(dmap, spec, instances)
    owed = len(mates) // 2  # converter pairs that still need two partner bays
    held: Dict[int, str] = {}  # instance -> the partner bay its mate reserved for it
    paired_bays: Set[str] = set()
    for i, (pid, ps) in enumerate(instances):
        tile = TILE_LIBRARY[pid]
        around = _inst_nets(ps, pid)
        if i in mates:
            around |= _inst_nets(instances[mates[i]][1], instances[mates[i]][0])
        sc = module_score(around)
        pair = bays.take(tile.preferred_zone, 2, sc) if i in mates and i not in held else None
        if i in mates and i not in held:
            owed -= 1
        if i in held:
            got: Optional[Tuple[str, Optional[str]]] = (held[i], None)
        elif pair is not None:
            got = (pair[0], None)
            held[mates[i]] = pair[1]  # type: ignore[assignment]
            paired_bays.update(b for b in pair if b)
        elif tile.footprint_u >= 2:
            got = bays.take(tile.preferred_zone, tile.footprint_u, sc)
        else:
            b1 = bays.take_single_prefer_unpaired(tile.preferred_zone, sc, owed if tile.preferred_zone == "POWER" else 0)
            got = (b1, None) if b1 else None
        if got is None:
            for p in ps:
                pl.unplaced.append({"ref": p.ref, "reason": f"no free {tile.preferred_zone.lower()} bay for {pid}"
                                    + (" (2U needs a bay pair)" if tile.footprint_u >= 2 else "")})
            continue
        bay, partner = got
        pl.tiles[bay] = pid
        if partner:
            pl.spans[partner] = bay
        g = group_of_pid.get(pid)
        if g is not None:
            rec_status = "registered" if TILE_LIBRARY[pid].project_tile != "planned" else "planned"
            pl.project_tiles[g.key] = {
                "part_id": pid, "bay": bay, "status": rec_status, "pins": dict(g.pins), "amps": list(g.amps),
                "passives": list(g.passives), "base_tile": g.base_tile, "board": g.board, "topology": g.topology,
            }
            for k, p in enumerate(ps):
                pl.sites[p.ref] = {"type": "project", "bay": bay, "channel": 0, "amp": k, "part_id": pid,
                                   "group": g.key}
            for r in g.passives:
                pl.sites[r] = {"type": "loop", "bay": bay, "part_id": pid, "group": g.key,
                               "layer": g.layers.get(r, 0), "value": by_ref[r].value}
            pl.issues.append(ImportIssue(
                "info", f"{g.key}: loop-local parts {', '.join(g.passives)} ride on project tile {pid} in bay {bay} "
                f"({g.base_tile} + {'blade' if g.board == 'blade' else 'preset loop cell'}); "
                + ("registered." if rec_status == "registered" else "assemble it from the build sheet and register it."),
                g.key))
            continue
        for ch, p in enumerate(ps):
            pl.sites[p.ref] = {"type": "tile", "bay": bay, "channel": ch, "part_id": pid}

    # MCU general-purpose pins: signals that leave the digital zone need bridge-capable pins
    for p in tiles:
        site = pl.sites.get(p.ref)
        if not site or not p.assignment or not p.tile or site.get("type") != "tile":
            continue
        pm = TILE_PIN_MAPS[p.tile]
        pool_fns = [f for f in pm.functions(site["channel"]) if f.pool]
        if not pool_fns:
            continue
        bridge = set(spec.bays[site["bay"]].bridge_pins)
        idx = [i for i, fn in enumerate(p.assignment.functions) if fn in {f.name for f in pool_fns}]
        if not idx:
            continue

        def leaves_digital(i: int) -> bool:
            net = dmap.nets[dmap.node_net[p.nodes[i]]]
            if net.name in boundary_nets:
                return True  # a boundary port lands on an instrument tap outside the digital zone
            for r, j in net.pins:
                q = by_ref[r]
                if q is p or (r not in sel_refs and q.cls in ("TILE", "PASSIVE", "BLANK", "SKIPPED", "ABSORBED")):
                    continue
                if q.cls == "TILE" and q.zone == "DIGITAL":
                    continue
                if q.cls in ("SIM_ONLY", "PARASITIC", "BLANK", "SKIPPED", "ABSORBED", "SUPPLY"):
                    continue
                return True
            return False

        def to_tile(i: int) -> bool:
            """The signal lands on an analog/power tile here, which only bridge pins reach."""
            net = dmap.nets[dmap.node_net[p.nodes[i]]]
            return any(r in sel_refs and r != p.ref and by_ref[r].cls in ("TILE", "PASSIVE")
                       and by_ref[r].zone != "DIGITAL" for r, _ in net.pins)

        need = sorted(idx, key=lambda i: (not to_tile(i), not leaves_digital(i), i))
        fns_by_pref = sorted(pool_fns, key=lambda f: (int(f.target[1]) not in bridge, f.pool))  # type: ignore[arg-type]
        funcs = list(p.assignment.functions)
        chosen: Dict[int, str] = {}
        # keep a name match (pwm1 -> PWM_CTRL) when its pin suits the signal
        for i in need:
            f0 = pm.fn(funcs[i] or "", site["channel"])
            if f0 is None or not any(a == p.pins[i].lower() for a in f0.aliases):
                continue
            on_bridge = int(f0.target[1]) in bridge  # type: ignore[arg-type]
            if leaves_digital(i) or not on_bridge:
                chosen[i] = f0.name
        for i in need:
            if i in chosen:
                continue
            f = next((f for f in fns_by_pref if f.name not in chosen.values()
                      and (leaves_digital(i) or int(f.target[1]) not in bridge  # type: ignore[arg-type]
                           or all(int(g.target[1]) in bridge for g in fns_by_pref if g.name not in chosen.values()))), None)  # type: ignore[arg-type]
            if f is None:
                f = next((f for f in fns_by_pref if f.name not in chosen.values()), None)
            if f is not None:
                chosen[i] = f.name
        for i in idx:
            funcs[i] = chosen.get(i)
        site["functions"] = funcs

    # ------------------------------------------------------------------ skipped parts (no tile, no bay)
    for p in selected:
        if p.cls == "SKIPPED":
            pl.sim_links.append({"ref": p.ref, "reason": f"{p.label}: skipped (no tile in the library); "
                                                         "simulated with its model, not wired on the bench"})

    # ------------------------------------------------------------------ blank parts (reserve a bay)
    for p in selected:
        if p.cls != "BLANK":
            continue
        zone = p.zone or "ANALOG"
        b = bays.take_single_prefer_unpaired(zone, module_score(_signal_nets([p.ref])))
        if b is None:
            pl.unplaced.append({"ref": p.ref, "reason": f"no free {zone.lower()} bay to reserve for its blank tile"})
            continue
        pl.sites[p.ref] = {"type": "blank", "bay": b, "zone": zone}
        pl.sim_links.append({"ref": p.ref, "reason": f"{p.label}: bay {b} reserved for a blank tile (P1.2); "
                                                     "simulated with its model, not wired on the bench"})

    # ------------------------------------------------------------------ passives (ADR-003 §1-§3)
    passives = sorted((p for p in selected if p.cls == "PASSIVE" and p.ref not in in_loop),
                      key=lambda p: (p.top_ref, p.ref))
    ground_nets = {n.name for n in dmap.nets.values() if n.kind == "ground"}
    ptile_bays: Dict[str, Dict[str, object]] = {}  # part_id -> list of {"bay", "free": [positions]}

    def ends(p: MappedPart) -> Tuple[str, str]:
        return dmap.node_net[p.nodes[0]], dmap.node_net[p.nodes[1]]

    def new_ptile(pid: str, refs: Sequence[str] = ()) -> Optional[str]:
        b = bays.take_single_prefer_unpaired("ANALOG", module_score(_signal_nets(refs)))
        if b is None:
            return None
        pl.tiles[b] = pid
        if TILE_LIBRARY[pid].power_pads:
            pl.rails.setdefault(b, {})["GND"] = 0.0
        return b

    # 1. dividers: resistors that set a ratio and are small next to a matrix route go on a PT-S4
    #    strap tile with everything else on their tap node, so the tap stays on the tile
    sens = matrix_sensitive(dmap, [p.ref for p in passives], in_loop)
    taken: Set[str] = set()
    for tap in sorted(set(sens.values())):
        on_tap = [p for p in passives if p.ref not in taken and len(p.nodes) == 2 and tap in ends(p)
                  and p.kind in ("R", "C", "L")]
        if len(on_tap) < 2 or len(on_tap) > _S4_POSITIONS:
            for p in on_tap:
                if p.ref in sens:
                    pl.issues.append(ImportIssue(
                        "warning", f"PASSIVE_MATRIX_RATIO: {p.ref} ({p.value:g} Ohm) sets a ratio at '{tap}' and is "
                        f"under 100x the matrix route resistance; expect a few % error.", p.ref))
            continue
        b = new_ptile("PT_S4", [p.ref for p in on_tap])
        if b is None:
            break
        positions = TILE_LIBRARY["PT_S4"].positions
        for k, p in enumerate(on_tap):
            own = positions[k][0]
            other = [n for n in ends(p) if n != tap][0] if ends(p)[0] != ends(p)[1] else tap
            jumper = "GND" if other in ground_nets else "PIN"
            if jumper == "PIN" and p.kind == "R":
                # a divider fed from a supply rail: a matrix route would put ~130 Ohm in series with the
                # top resistor (dual-fan INA reference: -1 %). Jumper it to the bay's own rail pad and set
                # that rail to the net's voltage, as the bench does for IC supply pins (ADR-003 §2).
                pad = _rail_pad(dmap.nets[other])
                if pad is not None:
                    rails_b = pl.rails.setdefault(b, {})
                    if pad not in rails_b or abs(rails_b[pad] - float(dmap.nets[other].voltage)) < 1e-9:  # type: ignore[arg-type]
                        rails_b[pad] = float(dmap.nets[other].voltage)  # type: ignore[arg-type]
                        jumper = pad
            pins = [6 if n == tap else (0 if (n in ground_nets or jumper not in ("GND", "PIN")) else own)
                    for n in ends(p)]
            pl.sites[p.ref] = {"type": "ptile", "bay": b, "part_id": "PT_S4", "position": k + 1, "pins": pins,
                               "value": p.value, "jumper": jumper}
            taken.add(p.ref)

    # 2. decade values that tolerate the matrix stay on the RC banks (grounded ones may leave in step 4)
    free_rc = list(spec.rc_blocks) if use_rc_banks else []
    pending: List[MappedPart] = []
    for p in passives:
        if p.ref in taken:
            continue
        placed = False
        if p.value is not None and p.kind in ("R", "C") and p.ref not in sens:
            rc_score = module_score(_signal_nets([p.ref])) or {}
            rc_order = sorted(free_rc, key=lambda b: (-rc_score.get(spec.node_module(b), 0.0)
                                                      if spec.hierarchical else 0.0, free_rc.index(b)))
            if spec.hierarchical and rc_score:
                # a bank in a module the part does not touch would put its nets on global lanes;
                # a passive tile next to its neighbours keeps them local instead
                rc_order = [b for b in rc_order if rc_score.get(spec.node_module(b), 0.0) > 0]
            for rc in rc_order:
                vals = spec.rc_block_values.get(rc, {})
                options = vals.get("r_ohms", []) if p.kind == "R" else vals.get("c_farads", [])
                if any(_near(p.value, o) for o in options):
                    free_rc.remove(rc)
                    pl.sites[p.ref] = {"type": "rc_bank", "rc": rc, "value": p.value}
                    placed = True
                    break
        if not placed:
            pending.append(p)

    # 3. the rest on THT passive tiles: grounded parts on PT-G4, the others on PT-Q4
    open_tiles: Dict[str, List[Tuple[str, List[int]]]] = {"PT_G4": [], "PT_Q4": []}
    for p in pending:
        if p.kind not in ("R", "C", "L") or len(p.nodes) != 2:
            pl.unplaced.append({"ref": p.ref, "reason": "only two-terminal R, C and L fit a passive tile"})
            continue
        e = ends(p)
        grounded = [i for i, n in enumerate(e) if n in ground_nets]
        pid = "PT_G4" if len(grounded) == 1 else "PT_Q4"
        slot = None
        for bay_id, free in open_tiles[pid]:
            if free:
                slot = (bay_id, free.pop(0))
                break
        if slot is None:
            b = new_ptile(pid, [p.ref])
            if b is None:
                pl.unplaced.append({"ref": p.ref, "reason": "no free analog bay for a passive tile"})
                continue
            free = list(range(len(TILE_LIBRARY[pid].positions)))
            open_tiles[pid].append((b, free))
            slot = (b, free.pop(0))
        a_pin, b_pin = TILE_LIBRARY[pid].positions[slot[1]]
        if pid == "PT_G4":
            pins = [0 if i in grounded else a_pin for i in range(2)]
        else:
            pins = [a_pin, b_pin]
        pl.sites[p.ref] = {"type": "ptile", "bay": slot[0], "part_id": pid, "position": slot[1] + 1, "pins": pins,
                           "value": p.value}
        lo_hi = _THT_RANGE.get(p.kind)
        if lo_hi and p.value is not None and not (lo_hi[0] <= p.value <= lo_hi[1]):
            pl.issues.append(ImportIssue(
                "warning", f"PASSIVE_VALUE_RANGE: {p.ref} = {p.value:g} is outside the socketed THT range "
                f"({lo_hi[0]:g}-{lo_hi[1]:g}); use an SMT passive tile.", p.ref))

    # 4. grounded parts on the RC banks (filter caps, pull-downs, divider bottoms) return through the
    #    matrix and share one GND_RETURN lane, so one part's return current moves the others' ground
    #    (dual-fan S2: the imon filter cap steps temp_out by 0.5 mV). Bays left over after step 3
    #    take them on PT-G4 tiles, which return on the bay GND pad. Last, so a part that needs a
    #    tile never loses its bay to one the banks already hold: what fits (the partitioner's
    #    oracle) does not change. Hierarchical boards keep the part in its bank's module.
    n_g4 = len(TILE_LIBRARY["PT_G4"].positions)
    for p in passives:
        site = pl.sites.get(p.ref)
        if site is None or site.get("type") != "rc_bank" or len(p.nodes) != 2:
            continue
        e = ends(p)
        grounded = [i for i, n in enumerate(e) if n in ground_nets]
        if len(grounded) != 1:
            continue
        mod = spec.node_module(site["rc"]) if spec.hierarchical else None
        slot = None
        for bay_id, free in open_tiles["PT_G4"]:
            if free and (mod is None or spec.bays[bay_id].module == mod):
                slot = (bay_id, free.pop(0))
                break
        if slot is None:
            if not any(b not in bays.used and (mod is None or spec.bays[b].module == mod)
                       for b in spec.zone_bays("ANALOG")):
                continue
            b = bays.take_single_prefer_unpaired("ANALOG", {mod: 1.0} if mod is not None else None)
            assert b is not None
            pl.tiles[b] = "PT_G4"
            pl.rails.setdefault(b, {})["GND"] = 0.0
            free = list(range(n_g4))
            open_tiles["PT_G4"].append((b, free))
            slot = (b, free.pop(0))
        a_pin, _b_pin = TILE_LIBRARY["PT_G4"].positions[slot[1]]
        pl.sites[p.ref] = {"type": "ptile", "bay": slot[0], "part_id": "PT_G4", "position": slot[1] + 1,
                           "pins": [0 if i in grounded else a_pin for i in range(2)], "value": p.value}

    # ------------------------------------------------------------------ module refinement (ADR-004)
    if spec.hierarchical:
        _refine_modules(spec, pl, {r: _signal_nets([r]) for r in pl.sites}, keep=paired_bays)

    # ------------------------------------------------------------------ rails
    for p in tiles:
        site = pl.sites.get(p.ref)
        if not site:
            continue
        bay = site["bay"]
        tile = TILE_LIBRARY[p.tile]  # type: ignore[index]
        rails = pl.rails.setdefault(bay, {})
        pm = TILE_PIN_MAPS[p.tile]  # type: ignore[index]
        assert p.assignment is not None
        for i, fn in enumerate(p.assignment.functions):
            f = pm.fn(fn, site["channel"]) if fn else None
            if f is None or f.target[0] != "pad":
                continue
            pad = str(f.target[1])
            net = dmap.nets[dmap.node_net[p.nodes[i]]]
            v = 0.0 if net.kind == "ground" else net.voltage
            if net.kind == "ground" and pad in ("VNEG",):
                v = 0.0
            if v is None:
                pl.issues.append(ImportIssue("warning", f"{p.ref}: rail '{net.name}' has no voltage; set it in the design.", p.ref))
                continue
            if pad in rails and abs(rails[pad] - v) > 1e-9:
                pl.issues.append(ImportIssue(
                    "warning", f"Bay {bay}: {pad} is {rails[pad]} V for one channel and {v} V for {p.ref}; kept {rails[pad]} V.", bay))
                continue
            rails[pad] = v
        for pad in tile.power_pads:
            if pad in ("GND", "PGND", "VNEG") and pad not in rails:
                rails[pad] = 0.0

    # ------------------------------------------------------------------ nets
    _wire(dmap, spec, pl, selected, sel_refs, boundary)
    return pl


def _rail_pad(net: ENet) -> Optional[str]:
    """The analog bay pad that can carry rail ``net`` to a PT-S4 jumper (``VPOS``/``VNEG``), or None."""
    if net.kind != "rail" or net.voltage is None:
        return None
    lo, hi = ZONE_VOLTAGE_LIMITS["ANALOG"]
    if 0.0 < net.voltage <= hi:
        return "VPOS"
    if lo <= net.voltage < 0.0:
        return "VNEG"
    return None


def _pin_endpoint(dmap: DesignMap, pl: Placement, p: MappedPart, i: int) -> Tuple[Optional[tuple], str]:
    """Endpoint for pin ``i`` of a placed part, and its kind: pin | pad | none."""
    site = pl.sites.get(p.ref)
    if site is None:
        return None, "none"
    if site["type"] == "tile":
        assert p.assignment is not None and p.tile
        funcs = site.get("functions") or p.assignment.functions
        fn = funcs[i] if i < len(funcs) else None
        if fn is None:
            return None, "virtual"
        f = TILE_PIN_MAPS[p.tile].fn(fn, site["channel"])
        if f is None:
            return None, "virtual"
        if f.target[0] == "pad":
            return None, "pad"
        return (site["bay"], int(f.target[1])), "pin"  # type: ignore[arg-type]
    if site["type"] in ("project", "loop"):
        net = dmap.node_net[p.nodes[i]]
        pt = pl.project_tiles.get(site["group"], {})
        pin = pt.get("pins", {}).get(net)
        if pin is not None:
            return (site["bay"], int(pin)), "pin"
        if dmap.nets[net].kind in ("ground", "rail"):
            return None, "pad"
        if site["type"] == "project" and p.assignment and p.tile:
            fn = p.assignment.functions[i] if i < len(p.assignment.functions) else None
            f = TILE_PIN_MAPS[p.tile].fn(fn) if fn else None
            if f is not None and f.target[0] == "pad":
                return None, "pad"
        return None, "internal"
    if site["type"] == "rc_bank":
        return (site["rc"], "T1" if i == 0 else "T2"), "pin"
    if site["type"] in ("pair", "ptile"):
        pin = int(site["pins"][i])
        if pin == 0:
            return None, "pad"
        return (site["bay"], pin), "pin"
    return None, "none"


def _wire(dmap: DesignMap, spec: BoardSpec, pl: Placement, selected: List[MappedPart], sel_refs: Set[str],
          boundary: Sequence[BoundaryPort]) -> None:
    by_ref = {p.ref: p for p in dmap.parts}
    awg = list(spec.awg_channels)
    scope = list(spec.scope_channels)
    smu_free = [True]
    eload_free = [True]
    la_free = [True]
    bmap = {b.net: b for b in boundary}
    #: nets whose design source got no instrument (audit G-1): net -> why
    starved: Dict[str, str] = {}

    def take_tap(role: str, net: ENet, why: str, digital: bool = False) -> Optional[tuple]:
        inst: Optional[tuple] = None
        if role == "drive":
            if awg:
                inst = (awg.pop(0), "OUT")
        elif role == "dc":
            if smu_free[0]:
                smu_free[0] = False
                inst = ("DMM_SMU", "OUT")
            elif awg:
                inst = (awg.pop(0), "OUT")
        elif role == "observe":
            if digital and la_free[0]:
                la_free[0] = False
                inst = ("LOGIC_ANALYZER", "CH0")
            elif scope:
                inst = (scope.pop(0), "IN")
        elif role == "load":
            if eload_free[0]:
                eload_free[0] = False
                inst = ("ELOAD", "IN")
        elif role == "supply":
            inst = ("VOUT_PWR", "RAIL")
        pl.taps.append({"net": net.name, "role": role, "instrument": inst[0] if inst else None,
                        "sim_only": inst is None, "reason": why})
        if inst is None and role in ("drive", "dc") and why != "boundary port":
            kind = "AWG" if role == "drive" else "DC source (DMM/SMU or AWG)"
            n_have = len(spec.awg_channels) + (1 if role == "dc" else 0)
            msg = (f"{why} on net '{net.name}' needs an {kind} channel, but the {spec.profile_id} board has "
                   f"{len(spec.awg_channels)} AWG channel(s) and they are taken. It is simulated as an ideal "
                   "source, not driven by an instrument: the board results for this net are not what the bench "
                   "would show.")
            starved[net.name] = (f"no free {kind} ({n_have} on the board): the source is simulated ideally, "
                                 "not driven by an instrument")
            pl.issues.append(ImportIssue("warning", msg, net.name))
        return inst

    for net in dmap.nets.values():
        if net.kind in ("virtual",):
            if any(r in sel_refs for r, _ in net.pins) and net.name in bmap:
                pl.sim_links.append({"net": net.name, "reason": "data or stimulus that exists only in simulation"})
            continue
        pins_here = [(by_ref[r], i) for r, i in net.pins if r in sel_refs]
        if not pins_here:
            continue
        eps: List[tuple] = []
        sense_eps: List[tuple] = []
        power_eps = False
        digital_only = True
        roles: Set[str] = set()
        est_ma = 1.0
        for p, i in pins_here:
            ep, kind = _pin_endpoint(dmap, pl, p, i)
            if ep is None:
                if kind == "virtual" or p.cls in ("BLANK", "SKIPPED"):
                    pass
                continue
            if p.cls == "TILE" and p.tile:
                tdef = TILE_LIBRARY[pl.sites[p.ref].get("part_id") or p.tile]
                pin = tdef.pins.get(int(ep[1]))
                if pin is not None:
                    roles.add(pin.role)
                    if pin.role == "PWR_HIGH_I":
                        power_eps = True
                        est_ma = max(est_ma, min(pin.est_current_ma, 2500.0))
                    if tdef.preferred_zone != "DIGITAL":
                        digital_only = False
                fn = p.assignment.functions[i] if p.assignment else None
                f = TILE_PIN_MAPS[p.tile].fn(fn) if fn else None
                if f is not None and f.sense_pin is not None:
                    sense_eps.append((ep[0], f.sense_pin))
            else:
                digital_only = False
            eps.append(ep)

        # Kelvin: signal-level endpoints on a shunt's power terminal use its sense pin
        if sense_eps and power_eps:
            signal_eps = [e for e in eps if not _is_power_pin(pl, e)]
            if signal_eps:
                eps = [e for e in eps if e not in signal_eps]
                pl.nets.append(_lnet(_net_name(f"{net.name}_SENSE"), [sense_eps[0], *signal_eps], net, "AUTO", 1.0,
                                     _vmax(dmap, net, pl), design_net=net.name))

        # sources, off-board models and boundary ports -> instruments
        for p, i in pins_here:
            if p.cls == "SOURCE" and p.instrument and i == 0:
                if net.kind == "ground":
                    continue
                if p.instrument == "SUPPLY":
                    continue  # the bay rail / bench supply provides it
                inst = take_tap("drive" if p.instrument == "AWG" else "dc", net, f"{p.ref} ({p.label[:24]})")
                if inst:
                    eps.append(inst)
            elif p.cls == "OFFBOARD" and net.kind != "ground":
                if i == 0 or (i < len(p.directions) and p.directions[i] == "out"):
                    role = "load" if (p.instrument == "ELOAD" and i == 0) else ("dc" if p.instrument == "DMM_SMU" and i == 0 else "drive")
                    inst = take_tap(role, net, f"{p.ref} ({p.label}) stands in by instrument")
                    if inst:
                        eps.append(inst)
        if net.name in bmap and net.kind != "ground":
            b = bmap[net.name]
            if b.direction == "drive":
                role = "supply" if net.kind in ("power", "rail") else "drive"
            else:
                role = "load" if net.kind == "power" else "observe"
            if not (net.kind == "rail" and role == "supply"):
                inst = take_tap(role, net, "boundary port", digital=digital_only)
                if inst:
                    eps.append(inst)

        # a tile that carries a part (FB divider) reaches that part's far net through a link pin
        for t in selected:
            if t.cls != "TILE" or not t.tile or t.ref not in pl.sites:
                continue
            for q in dmap.parts:
                if q.absorbed_by != t.ref or not q.reason.startswith("link:"):
                    continue
                link_fn = q.reason.split(":", 2)[1]
                far = [dmap.node_net[n] for n in q.nodes]
                if net.name in far and net.kind != "ground" and not any(
                        dmap.node_net[t.nodes[j]] == net.name for j in range(len(t.nodes))):
                    f = TILE_PIN_MAPS[t.tile].fn(link_fn, pl.sites[t.ref]["channel"])
                    if f is not None and f.target[0] == "pin":
                        ep = (pl.sites[t.ref]["bay"], int(f.target[1]))  # type: ignore[arg-type]
                        if ep not in eps:
                            eps.append(ep)
                            power_eps = power_eps or _is_power_pin(pl, ep)

        if net.kind == "ground":
            if eps:
                eps.append(("GND", "RAIL"))
                pl.nets.append(_lnet("GND_RETURN", eps, net, "AUTO", 1.0, 0.3, design_net=net.name, min_v=0.0))
            continue
        if net.kind == "rail":
            if eps:
                v = abs(net.voltage or 0.0)
                pwr_pins = [e for e in eps if isinstance(e[1], int) and spec.bays.get(e[0]) is not None
                            and spec.bays[e[0]].zone == "POWER" and e[1] in spec.bays[e[0]].power_relay_pins]
                if pwr_pins and len(pwr_pins) == len(eps) and any(
                        pl.rails.get(b, {}).get("VIN_PWR") == net.voltage for b in pl.rails):
                    eps.append(("VIN_PWR", "RAIL"))
                elif v <= 15.0:
                    inst = take_tap("dc", net, f"rail '{net.name}' ({net.voltage} V) for parts not supplied by a bay pad")
                    if inst:
                        eps.append(inst)
                    else:
                        pl.sim_links.append({"net": net.name, "reason": "no DC tap left for the rail-tied parts"})
                        continue
                else:
                    pl.sim_links.append({"net": net.name, "reason": f"pins tied to the {v:g} V rail cannot be reached "
                                         "through the signal fabric (rail taps stop at 15 V)"})
                    for e in eps:
                        pl.issues.append(ImportIssue("warning", f"{e[0]}.P{e[1]} is tied to '{net.name}' ({v:g} V) in the design; "
                                                     "not wired on the bench.", str(e[0])))
                    continue
        eps = list(dict.fromkeys(tuple(e) for e in eps))
        if len(eps) < 2:
            on_one_tile = len({pl.sites.get(p.ref, {}).get("bay") for p, _i in pins_here}) == 1 and all(
                pl.sites.get(p.ref, {}).get("type") in ("ptile", "loop", "project") for p, _i in pins_here)
            if net.name in starved:
                pl.sim_links.append({"net": net.name, "reason": starved[net.name]})
            elif len(eps) == 1 and not on_one_tile:
                pl.sim_links.append({"net": net.name, "reason": "only one bench endpoint (the rest is simulation-only or a blank tile)"})
            continue
        nclass = "OPEN_DRAIN" if roles and roles <= {"OPEN_DRAIN"} else "AUTO"
        vmax = _vmax(dmap, net, pl)
        ln = _lnet(_net_name(net.name), eps, net, nclass, est_ma if power_eps else 1.0, vmax, design_net=net.name)
        bound = current_bound(dmap, net, vmax)
        if bound is not None:
            ln["current_bound_ma"], ln["current_bound_why"] = bound
        pl.nets.append(ln)


def current_bound(dmap: DesignMap, net: ENet, vmax: float) -> Optional[Tuple[float, str]]:
    """Worst-case current (mA) the design's resistors can draw from ``net``, and which one sets it.

    Imported nets get a nominal 1 mA (the placer cannot know the real current before a run), so a
    5 ohm load wired through the signal fabric used to pass ERC (audit SIM-03, G-2). A resistor from
    the net to ground or to a fixed rail draws at most ``|V_net - V_rail| / R`` with the net anywhere
    in its voltage range: a bound, not a prediction. Resistors to other signal nets are left out.
    """
    if net.kind != "signal":
        return None  # power and rail nets are classed and rated as power nets already
    vmin = -vmax if any((n.voltage or 0.0) < 0 for n in dmap.nets.values() if n.kind in ("rail", "power")) else 0.0
    best: Optional[Tuple[float, str]] = None
    for r, i in net.pins:
        p = dmap.part(r)
        if p is None or p.kind != "R" or not p.value or p.value <= 0 or len(p.nodes) != 2 or i > 1:
            continue
        other = dmap.nets.get(dmap.node_net.get(p.nodes[1 - i], ""))
        if other is None or other.name == net.name:
            continue
        if other.kind == "ground":
            v_other, where = 0.0, "ground"
        elif other.kind in ("rail", "power") and other.voltage is not None:
            v_other, where = float(other.voltage), f"the {other.voltage:g} V rail"
        else:
            continue
        span = max(abs(vmax - v_other), abs(vmin - v_other))
        ma = span / p.value * 1000.0
        if best is None or ma > best[0]:
            best = (round(ma, 3), f"{p.ref} = {p.value:g} ohm to {where}, {span:g} V across it at most")
    return best


def _is_power_pin(pl: Placement, ep: tuple) -> bool:
    bay, pin = ep
    pid = pl.tiles.get(bay)
    if not pid or not isinstance(pin, int):
        return False
    pd = TILE_LIBRARY[pid].pins.get(pin)
    return bool(pd and pd.role == "PWR_HIGH_I")


def _net_name(name: str) -> str:
    out = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in name.upper())
    return out or "NET"


def _vmax(dmap: DesignMap, net: ENet, pl: Placement) -> float:
    if net.voltage is not None:
        return abs(net.voltage)
    rails = [abs(n.voltage) for n in dmap.nets.values() if n.kind in ("rail", "power") and n.voltage is not None]
    if net.kind == "power":
        return max(rails) if rails else 24.0
    # signal: the highest supply of the analog / digital tiles on it; power-tile control pins
    # (FB, ENA) cap it at their own rating
    hi = 0.0
    ctrl = []
    for r, i in net.pins:
        site = pl.sites.get(r)
        if site is None:
            # a part outside this placement (the far side of a boundary port): its own supply sets the level
            q = next((p for p in dmap.parts if p.ref == r), None)
            if q is not None and q.cls in ("TILE", "BLANK", "SKIPPED") and q.zone != "POWER":
                sup = [abs(dmap.nets[dmap.node_net[q.nodes[j]]].voltage or 0.0) for j, d in enumerate(q.directions)
                       if d == "supply" and dmap.nets[dmap.node_net[q.nodes[j]]].kind in ("rail", "power")]
                if sup:
                    hi = max(hi, max(sup))
            continue
        if site.get("type") in ("tile", "project"):
            pid = site["part_id"]
            if TILE_LIBRARY[pid].preferred_zone == "POWER":
                ep, _ = _pin_endpoint(dmap, pl, next(p for p in dmap.parts if p.ref == r), i)
                if ep is not None:
                    pd = TILE_LIBRARY[pid].pins.get(int(ep[1]))
                    if pd is not None:
                        ctrl.append(pd.max_v)
                continue
            for rail, v in pl.rails.get(site["bay"], {}).items():
                hi = max(hi, abs(v))
    if hi:
        return hi
    if ctrl:
        return min(ctrl)
    return 3.3


def _lnet(name: str, eps: List[tuple], net: ENet, nclass: str, est_ma: float, vmax: float, *,
          design_net: str, min_v: Optional[float] = None) -> dict:
    seen: List[tuple] = []
    for e in eps:
        if e not in seen:
            seen.append(e)
    return {
        "name": name,
        "endpoints": [list(e) for e in seen],
        "net_class": nclass,
        "est_current_ma": float(est_ma),
        "max_voltage_v": float(round(vmax, 3)),
        "min_voltage_v": float(min_v if min_v is not None else (min(0.0, net.voltage) if net.voltage is not None else 0.0)),
        "design_net": design_net,
    }


def apply_placement(bench, pl: Placement, *, route: bool = True) -> dict:
    """Load a placement onto a ``VirtualBench`` like a preset: clear, seat, rails, nets, route, ERC."""
    from .router import LogicalNet

    bench.clear_board()
    for bay, pid in pl.tiles.items():
        bench.place_tile(bay, pid)
    for bay, rails in pl.rails.items():
        for rail, v in rails.items():
            bench.set_rail(bay, rail, v)
    for n in pl.nets:
        bench.connect_net(LogicalNet(
            name=n["name"], endpoints=[tuple(e) for e in n["endpoints"]], net_class=n.get("net_class", "AUTO"),
            est_current_ma=n.get("est_current_ma", 1.0), max_voltage_v=n.get("max_voltage_v", 3.3),
            min_voltage_v=n.get("min_voltage_v", 0.0), current_bound_ma=n.get("current_bound_ma"),
            current_bound_why=n.get("current_bound_why", "")))
    out: dict = {}
    if route and pl.nets:
        res = bench.route_all()
        out["routing"] = {"success": res.success, "failed": [list(f) for f in res.failed_nets],
                          "routed": len(res.allocations)}
    erc = bench.run_erc()
    out["erc"] = {"passed": erc.passed, "errors": [e.to_dict() if hasattr(e, "to_dict") else str(e) for e in erc.errors],
                  "warnings": [w.to_dict() if hasattr(w, "to_dict") else str(w) for w in erc.warnings]}
    return out
