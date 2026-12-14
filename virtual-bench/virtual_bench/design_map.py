"""Map an imported design onto Tessera resources (ADR-002 stage 2, issue #44).

``map_design(design)`` flattens the design IR down to parts that have a meaning on the bench
and classifies every part:

=============  ===========================================================================
``TILE``       a catalog tile (pins matched through ``pin_maps``)
``PASSIVE``    a plain R or C for an RC bank or a passive pair tile
``ABSORBED``   already on a tile's carrier board (buck catch diode, input/output caps)
``PARASITIC``  a capacitor ESR, inductor DCR or 0 V ammeter: kept in simulation, no hardware
``SOURCE``     an independent source the bench instruments stand in for (AWG, SMU, supply)
``OFFBOARD``   a sensor or load model (thermocouple, photodiode, fan): an instrument stands in
``SKIPPED``    a real part with no tile in the library: warned about and left off the board;
               it stays in every simulation (the default for parts without a tile)
``BLANK``      a part you chose to give a blank tile (P1.2): it reserves a bay, queued
``SIM_ONLY``   behavioural sources, code models, test fixtures: simulation only
``SUPPLY``     rail conditioning (filter R/C into a supply-only net): bay rails replace it
=============  ===========================================================================

Subcircuit instances are expanded when everything inside them can be built from tiles and
passives (an INA made of three op-amps, a buck stage made of the TPS5430 tile + inductor +
divider); a subcircuit that holds behavioural models stays one part.

Nets are merged across parasitics (ESR, DCR, ammeters) into *electrical nets*, which is what
the board wires; every original node name stays available for simulation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .design_ir import (
    GROUND_NAMES,
    Design,
    Element,
    FlatDesign,
    FlatLeaf,
    ImportIssue,
    SubcktDef,
    flatten,
    split_tokens,
)
from .part_identity import PartFacts
from .pin_maps import TILE_PIN_MAPS, PinAssignment, TileMatch, map_pins, match_tile, rank_tile
from .spec import TILE_LIBRARY
from .spice_expr import parse_number

__all__ = ["PART_CLASSES", "NO_TILE", "MappedPart", "ENet", "DesignMap", "map_design", "guess_rail_voltage"]

PART_CLASSES = ("TILE", "PASSIVE", "ABSORBED", "PARASITIC", "SOURCE", "OFFBOARD", "SKIPPED", "BLANK", "SIM_ONLY",
                "SUPPLY")
#: Real parts with no tile: SKIPPED (default, no bay) or BLANK (the user reserves a blank-tile bay).
#: Both stay in simulation as their model and are not wired on the bench.
NO_TILE = ("SKIPPED", "BLANK")
_SKIP_NOTE = "skipped: no tile in the library, stays in simulation only (set it to Blank tile to reserve a bay)"

_SIM_KINDS = set("BEGFHSWAN") | set("TOUYPK")
_SEMI_KINDS = set("DQJMZ")
_OFFBOARD_HINT = re.compile(
    r"fan|motor|bldc|load|lamp|heater|thermocouple|tc_|tctype|type_?k|photodiode|photo|^pd|sensor|ntc|ptc|"
    r"thermistor|ldr|battery|solar|antenna|speaker|piezo|stimul|bench|supply|source|plant",
    re.I,
)
_BLANK_FIRST = re.compile(r"driver|drv|ctrl|controller|shift|ldo|regul|level", re.I)
_ZONE_POWER = re.compile(r"ldo|reg|buck|boost|driver|drv|fet|mos|fan|motor|relay|power|pwr|bridge|efuse|switch|charger", re.I)
_ZONE_DIGITAL = re.compile(r"adc|dac|mcu|cpu|i2c|spi|uart|shift|level|logic|gate|flip|counter|eeprom|^74|digital|fpga|rtc|gpio", re.I)
_WAVE = re.compile(r"\b(pulse|pwl|sin|exp|sffm|am|trrandom|trnoise)\s*\(|\bac\b", re.I)


@dataclass
class MappedPart:
    ref: str
    cls: str
    kind: str
    label: str
    nodes: List[str]  # flat node names (original, before merging)
    pins: List[str]  # symbol pin names, same order as nodes
    top_ref: str
    tile: Optional[str] = None
    assignment: Optional[PinAssignment] = None
    zone: Optional[str] = None
    value: Optional[float] = None
    absorbed_by: Optional[str] = None
    instrument: Optional[str] = None
    reason: str = ""
    override: bool = False
    #: Pin index -> "in" | "out" | "bidir" | "supply" | "virtual" (signal flow, for the partitioner)
    directions: List[str] = field(default_factory=list)
    #: How the part matched its tile (level + evidence), or the module that could stand in for it.
    match: Optional[TileMatch] = None
    #: CORE_SUBSTITUTE: the module tile and its pin assignment, used if the user sets the part to TILE.
    substitute: Optional[str] = None
    substitute_assignment: Optional[PinAssignment] = None
    #: KiCad pin numbers / types / footprint, for pad-map pin matching (empty for SPICE parts).
    pin_numbers: List[str] = field(default_factory=list)
    pin_types: List[str] = field(default_factory=list)
    footprint: str = ""

    @property
    def bays(self) -> int:
        if self.cls == "TILE" and self.tile:
            return TILE_LIBRARY[self.tile].footprint_u
        return 1 if self.cls == "BLANK" else 0

    def to_dict(self) -> dict:
        return {
            "ref": self.ref, "cls": self.cls, "kind": self.kind, "label": self.label, "nodes": list(self.nodes),
            "pins": list(self.pins), "top_ref": self.top_ref, "tile": self.tile,
            "assignment": self.assignment.to_dict() if self.assignment else None, "zone": self.zone,
            "value": self.value, "absorbed_by": self.absorbed_by, "instrument": self.instrument,
            "reason": self.reason, "override": self.override, "directions": list(self.directions),
            "match": self.match.to_dict() if self.match else None, "substitute": self.substitute,
        }


@dataclass
class ENet:
    """An electrical net: original nodes merged across parasitics."""

    name: str
    members: List[str]
    kind: str = "signal"  # ground | rail | power | signal | virtual
    voltage: Optional[float] = None  # rail nets: DC level the bay pads get
    pins: List[Tuple[str, int]] = field(default_factory=list)  # (part ref, pin index)

    def to_dict(self) -> dict:
        return {"name": self.name, "members": list(self.members), "kind": self.kind, "voltage": self.voltage,
                "pins": [list(p) for p in self.pins]}


@dataclass
class DesignMap:
    design: Design
    flat: FlatDesign
    parts: List[MappedPart]
    nets: Dict[str, ENet]
    node_net: Dict[str, str]  # flat node -> electrical net name
    issues: List[ImportIssue]

    def part(self, ref: str) -> Optional[MappedPart]:
        return self._by_ref.get(ref)

    def __post_init__(self) -> None:
        self._by_ref = {p.ref: p for p in self.parts}

    def net_of(self, part: MappedPart, pin: int) -> str:
        return self.node_net[part.nodes[pin]]

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {c: 0 for c in PART_CLASSES}
        for p in self.parts:
            out[p.cls] += 1
        return out

    def tile_counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for p in self.parts:
            if p.cls == "TILE" and p.tile:
                out[p.tile] = out.get(p.tile, 0) + 1
        return out

    def summary(self) -> dict:
        return {
            "parts": len(self.parts),
            "classes": self.counts(),
            "tiles": self.tile_counts(),
            "nets": {k: sum(1 for n in self.nets.values() if n.kind == k) for k in ("signal", "power", "rail", "virtual", "ground")},
        }

    def to_dict(self) -> dict:
        return {
            "summary": self.summary(),
            "parts": [p.to_dict() for p in self.parts],
            "nets": [n.to_dict() for n in self.nets.values()],
            "issues": [i.to_dict() for i in self.issues],
        }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def guess_rail_voltage(name: str) -> Optional[float]:
    """``v3v3`` -> 3.3, ``v5`` -> 5, ``vin24`` -> 24, ``12v`` -> 12, ``v1v8`` -> 1.8, ``vneg5`` -> -5."""
    low = name.lower().split(".")[-1]
    neg = bool(re.search(r"neg|minus|vee|vss_?n|^-|m(?=\d)", low))
    m = re.search(r"(\d+)v(\d+)", low)
    if m:
        v = float(f"{m.group(1)}.{m.group(2)}")
    else:
        m = re.search(r"(\d+(?:p\d+)?)\s*v(?![a-z0-9])", low) or re.search(r"v[a-z_]*?(\d+(?:p\d+)?)$", low)
        if not m:
            return None
        v = float(m.group(1).replace("p", "."))
    if v <= 0 or v > 60:
        return None
    return -v if neg else v


def _source_dc(rest: str) -> Optional[float]:
    toks = split_tokens(rest)
    if not toks:
        return 0.0
    if toks[0].lower() == "dc" and len(toks) > 1:
        return parse_number(toks[1])
    v = parse_number(toks[0])
    return v


def _is_ammeter(leaf: FlatLeaf) -> bool:
    if leaf.kind != "V":
        return False
    rest = leaf.line.split(None, 3)[3] if len(leaf.line.split(None, 3)) > 3 else ""
    if _WAVE.search(rest):
        return False
    dc = _source_dc(rest)
    return dc is not None and dc == 0.0


class _UF:
    def __init__(self) -> None:
        self.p: Dict[str, str] = {}

    def find(self, a: str) -> str:
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _pick_name(members: Sequence[str], ground: bool) -> str:
    if ground:
        return "0"
    # prefer top-level names (no dots), then the shortest
    return sorted(members, key=lambda n: (n.count("."), len(n), n))[0]


# ---------------------------------------------------------------------------
# expansion decision
# ---------------------------------------------------------------------------


def _realizable(design: Design, sub: SubcktDef, defs: Dict[str, SubcktDef], depth: int = 0) -> Tuple[bool, str]:
    """A subcircuit can be expanded when it is built only from tiles, passives, parasitics and
    semiconductors one of its own tiles carries."""
    if depth > 12:
        return False, "nested too deeply"
    carriers: List[Tuple[str, Dict[str, str]]] = []  # (part_id, function -> local node)
    local_defs = {**defs, **sub.subckts}
    for el in sub.elements:
        if el.kind == "X" and el.model:
            pid = match_tile(kind="X", name=el.model)
            if pid:
                child = local_defs.get(el.model.lower()) or design.subckts.get(el.model.lower())
                ports = child.ports if child else [f"p{i}" for i in range(len(el.nodes))]
                asg = map_pins(pid, ports)
                carriers.append((pid, {f: el.nodes[i].lower() for i, f in enumerate(asg.functions) if f and i < len(el.nodes)}))
    for el in sub.elements:
        k = el.kind
        if k in ("R", "C"):
            continue
        if k == "L":
            continue
        if k == "V":
            if _WAVE.search(el.rest) or (_source_dc(el.rest) not in (0.0,)):
                return False, f"contains source {el.ref}"
            continue
        if k == "X" and el.model:
            if match_tile(kind="X", name=el.model):
                continue
            child = local_defs.get(el.model.lower()) or design.subckts.get(el.model.lower())
            if child is None:
                return False, f"{el.ref} has no definition"
            ok, why = _realizable(design, child, local_defs, depth + 1)
            if not ok:
                return False, f"{el.ref}: {why}"
            continue
        if k in _SEMI_KINDS:
            nodes = {n.lower() for n in el.nodes}
            carried = False
            for pid, fmap in carriers:
                for c in TILE_PIN_MAPS[pid].carries:
                    if c.kind != k:
                        continue
                    want = {fmap.get(c.between[0]) if c.between[0] != "GND" else None,
                            fmap.get(c.between[1]) if c.between[1] != "GND" else None}
                    gnd_nodes = {fmap.get("GND")} | set(GROUND_NAMES)
                    ok = all((w in nodes) for w in want if w) and (
                        "GND" not in c.between or bool(nodes & gnd_nodes))
                    if ok:
                        carried = True
            if not carried:
                return False, f"{el.ref} ({ELEMENT_NAMES.get(k, k)}) has no tile"
            continue
        return False, f"{el.ref} is a behavioural or simulation-only element"
    return True, ""


ELEMENT_NAMES = {"D": "diode", "Q": "BJT", "J": "JFET", "M": "MOSFET", "Z": "MESFET"}


# ---------------------------------------------------------------------------
# main entry
# ---------------------------------------------------------------------------


def _pin_info(p: "MappedPart") -> dict:
    """KiCad pin numbers, types and footprint for ``map_pins`` (empty for SPICE parts)."""
    return {"pin_numbers": p.pin_numbers, "pin_types": p.pin_types, "footprint": p.footprint}


def map_design(design: Design, *, overrides: Optional[Dict[str, str]] = None,
               rail_voltages: Optional[Dict[str, float]] = None,
               known_tiles: Optional[Sequence[str]] = None) -> DesignMap:
    """Flatten and classify ``design``. ``overrides`` maps a part ref (or a top-level instance
    ref) to a class from ``PART_CLASSES``; ``rail_voltages`` sets rail levels by net name."""
    overrides = {k.lower(): v.upper() for k, v in (overrides or {}).items()}
    rail_voltages = {k.lower(): float(v) for k, v in (rail_voltages or {}).items()}
    issues: List[ImportIssue] = []
    known = list(known_tiles) if known_tiles is not None else list(TILE_LIBRARY)
    is_kicad = design.source_kind == "kicad"

    expand_reason: Dict[str, str] = {}

    def expand(inst: Element, sub: SubcktDef, path: Tuple[str, ...]) -> bool:
        full = ".".join(path + (inst.ref,))
        if overrides.get(full.lower()) or overrides.get(inst.ref.lower()) and not path:
            return False
        if match_tile(kind="X", name=sub.name, known=known):
            return False
        ok, why = _realizable(design, sub, design.subckts)
        if not ok:
            expand_reason[full] = why
        return ok

    flat = flatten(design, expand)
    issues.extend(flat.issues)

    # ---- electrical nets: merge ground, ammeters, ESR and DCR ----
    uf = _UF()
    globals_gnd = {g.lower() for g in design.globals if g.lower() in GROUND_NAMES or "gnd" in g.lower()}
    for lf in flat.leaves:
        for n in lf.nodes:
            uf.find(n)
            if n in GROUND_NAMES or n in globals_gnd:
                uf.union("0", n)
    uf.find("0")
    node_users: Dict[str, List[FlatLeaf]] = {}
    for lf in flat.leaves:
        for n in lf.nodes:
            node_users.setdefault(n, []).append(lf)
    parasitic: Dict[str, str] = {}
    for lf in flat.leaves:
        if _is_ammeter(lf) and len(lf.nodes) == 2:
            uf.union(lf.nodes[0], lf.nodes[1])
            parasitic[lf.ref] = "0 V ammeter (current probe)"
    for lf in flat.leaves:
        if lf.kind != "R" or lf.value is None or lf.value > 1.0 or len(lf.nodes) != 2:
            continue
        for i, n in enumerate(lf.nodes):
            if n in GROUND_NAMES:
                continue
            others = [u for u in node_users.get(n, []) if u is not lf]
            if len(others) == 1 and others[0].kind in ("C", "L"):
                what = "ESR" if others[0].kind == "C" else "DCR"
                parasitic[lf.ref] = f"{what} of {others[0].ref}"
                uf.union(lf.nodes[1 - i], n)
                break

    groups: Dict[str, List[str]] = {}
    for n in list(uf.p):
        groups.setdefault(uf.find(n), []).append(n)
    node_net: Dict[str, str] = {}
    nets: Dict[str, ENet] = {}
    for root, members in groups.items():
        is_gnd = uf.find("0") == root
        name = _pick_name(members, is_gnd)
        nets[name] = ENet(name=name, members=sorted(members), kind="ground" if is_gnd else "signal")
        for m in members:
            node_net[m] = name

    # ---- classify leaves ----
    parts: List[MappedPart] = []
    for lf in flat.leaves:
        k = lf.kind
        pins = list(lf.pins_names()) if hasattr(lf, "pins_names") else []
        if k == "X":
            pins = list(lf.ports) if lf.ports else (list(lf.pin_names) or [str(i + 1) for i in range(len(lf.nodes))])
        elif lf.pin_names and len(lf.pin_names) == len(lf.nodes):
            pins = list(lf.pin_names)
        else:
            pins = [str(i + 1) for i in range(len(lf.nodes))]
        label = lf.subckt or (lf.model or "") or (lf.line.split(None, 3)[3][:40] if len(lf.line.split(None, 3)) > 3 else "")
        mp = MappedPart(ref=lf.ref, cls="SIM_ONLY", kind=k, label=label, nodes=list(lf.nodes), pins=pins,
                        top_ref=lf.top_ref, value=lf.value)
        name_hint = " ".join(filter(None, [lf.subckt, lf.model, lf.ref.split(".")[-1]]))
        if k == "X":
            el = design.element(lf.top_ref) if is_kicad else None
            if el is not None and not lf.path:
                facts = PartFacts(ref=el.where.rpartition(":")[2] or el.ref, value=el.value, lib_part=el.lib_part,
                                  model=lf.subckt or lf.model or "", footprint=el.footprint,
                                  description=el.description, fields=dict(el.fields), pin_count=len(lf.nodes))
                if len(el.pin_numbers) == len(lf.nodes):
                    mp.pin_numbers = list(el.pin_numbers)
                if len(el.pin_types) == len(lf.nodes):
                    mp.pin_types = list(el.pin_types)
                mp.footprint = el.footprint
            else:
                facts = PartFacts(model=lf.subckt or lf.model or "", pin_count=len(lf.nodes))
            m = rank_tile(facts, known=known)
            mp.match = m
            if m and not m.needs_confirm:
                pid = m.part_id
                mp.cls, mp.tile = "TILE", pid
                mp.assignment = map_pins(pid, pins, pool=False, **_pin_info(mp))
                mp.zone = TILE_LIBRARY[pid].preferred_zone
            elif _BLANK_FIRST.search(name_hint) or not _OFFBOARD_HINT.search(name_hint) or m is not None:
                mp.cls = "SKIPPED"
                why = expand_reason.get(lf.ref, "")
                mp.reason = "no catalog tile" + (f" ({why})" if why else "") + f"; {_SKIP_NOTE}"
                if m is not None:
                    mp.substitute = m.part_id
                    mp.substitute_assignment = map_pins(m.part_id, pins, pool=False, **_pin_info(mp))
                    mp.reason = f"no catalog tile for this part: {m.evidence}"
            else:
                mp.cls = "OFFBOARD"
                mp.reason = "sensor or load model; an instrument stands in on the bench"
        elif lf.ref in parasitic:
            mp.cls, mp.reason = "PARASITIC", parasitic[lf.ref]
        elif k in ("R", "L"):
            pid = match_tile(kind=k, value=lf.value, known=known)
            if pid:
                mp.cls, mp.tile = "TILE", pid
                mp.assignment = map_pins(pid, ["1", "2"])
                mp.zone = TILE_LIBRARY[pid].preferred_zone
            elif k == "R":
                mp.cls, mp.zone = "PASSIVE", "ANALOG"
            else:
                mp.cls, mp.zone, mp.reason = "SKIPPED", "POWER", f"inductor value has no tile (10 uH only); {_SKIP_NOTE}"
        elif k == "C":
            mp.cls, mp.zone = "PASSIVE", "ANALOG"
        elif k in _SEMI_KINDS:
            mp.cls, mp.reason = "SKIPPED", f"discrete {ELEMENT_NAMES.get(k, k)} with no tile; {_SKIP_NOTE}"
        elif k in ("V", "I"):
            mp.cls = "SOURCE"
        elif k in _SIM_KINDS:
            mp.cls, mp.reason = "SIM_ONLY", "behavioural or simulation-only element"
        parts.append(mp)

    by_ref = {p.ref: p for p in parts}

    # ---- stray capacitance (a coupling C of a couple of pF is a parasitic, not a part) ----
    for p in parts:
        if p.cls == "PASSIVE" and p.kind == "C" and p.value is not None and p.value <= 2e-12:
            p.cls, p.zone, p.reason = "PARASITIC", None, "stray coupling capacitance"

    # ---- general-purpose pins: give MCU GPIOs only to signals that exist on the bench ----
    node_pins: Dict[str, List[Tuple[MappedPart, int]]] = {}
    for p in parts:
        for i, n in enumerate(p.nodes):
            node_pins.setdefault(node_net[n], []).append((p, i))
    for p in parts:
        if p.cls != "TILE" or not p.tile or not any(f.pool for f in TILE_PIN_MAPS[p.tile].functions()):
            continue
        no_pool = []
        for i, n in enumerate(p.nodes):
            others = [(q, j) for q, j in node_pins[node_net[n]] if q is not p]
            sim_only = all(
                q.cls in ("SIM_ONLY", "PARASITIC")
                or (q.cls == "TILE" and q.assignment is not None and q.assignment.functions[j] is None
                    and not any(f.pool for f in TILE_PIN_MAPS[q.tile].functions()))  # type: ignore[index]
                for q, j in others
            )
            if others and sim_only:
                no_pool.append(i)
        p.assignment = map_pins(p.tile, p.pins, no_pool=no_pool, **_pin_info(p))
    for p in parts:
        if p.cls == "TILE" and p.assignment and p.assignment.virtual:
            p.reason = "simulation-only pins: " + ", ".join(p.assignment.virtual)

    # ---- user overrides ----
    for p in parts:
        ov = overrides.get(p.ref.lower()) or overrides.get(p.top_ref.lower())
        if ov and ov in PART_CLASSES and ov != p.cls:
            if ov == "TILE" and not p.tile and p.substitute:
                # The user accepted the module tile as a stand-in for the bare chip (CORE_SUBSTITUTE).
                p.tile, p.assignment = p.substitute, p.substitute_assignment
                p.zone = TILE_LIBRARY[p.substitute].preferred_zone
                p.cls, p.override = "TILE", True
                handled = p.assignment.absorbed if p.assignment else []
                p.reason = (f"set by you (TILE): {TILE_LIBRARY[p.substitute].part_name} stands in for this part"
                            + (f"; handled on the module: {', '.join(handled[:6])}" + (" ..." if len(handled) > 6 else "")
                               if handled else ""))
                continue
            if ov == "TILE" and not p.tile:
                issues.append(ImportIssue("warning", f"{p.ref}: cannot force TILE, no tile matches it.", p.ref))
                continue
            p.cls, p.override = ov, True
            p.reason = f"set by you ({ov})"

    # ---- pins per electrical net ----
    for p in parts:
        for i, n in enumerate(p.nodes):
            nets[node_net[n]].pins.append((p.ref, i))

    def fn_net(p: MappedPart, fn: str) -> Optional[str]:
        if not p.assignment:
            return None
        for i, f in enumerate(p.assignment.functions):
            if f == fn:
                return node_net[p.nodes[i]]
        return None

    # ---- absorbed parts (carried by a tile) ----
    for t in parts:
        if t.cls != "TILE" or not t.tile:
            continue
        for c in TILE_PIN_MAPS[t.tile].carries:
            a = "0" if c.between[0] == "GND" else fn_net(t, c.between[0])
            b = "0" if c.between[1] == "GND" else (None if c.between[1] == "ANY" else fn_net(t, c.between[1]))
            if a is None or (b is None and c.between[1] != "ANY"):
                continue
            for p in parts:
                if p.cls not in ("PASSIVE",) + NO_TILE or p.kind != c.kind or p.override or len(p.nodes) != 2:
                    continue
                pn = [node_net[n] for n in p.nodes]
                if c.between[1] == "ANY":
                    hit = a in pn and "0" not in pn and len(set(pn)) == 2
                else:
                    hit = set(pn) == {a, b}
                if hit:
                    p.cls, p.absorbed_by = "ABSORBED", t.ref
                    p.reason = f"link:{c.link}:{c.note}" if c.link else c.note
                    p.zone = None

    # ---- net kinds and rail levels ----
    for net in nets.values():
        if net.kind == "ground":
            continue
        pad = power = signal = False
        for ref, i in net.pins:
            p = by_ref[ref]
            if p.cls == "TILE" and p.assignment:
                fn = p.assignment.functions[i] if i < len(p.assignment.functions) else None
                f = TILE_PIN_MAPS[p.tile].fn(fn) if fn and p.tile else None
                if f is None:
                    continue
                if f.target[0] == "pad":
                    pad = True
                else:
                    tp = TILE_LIBRARY[p.tile].pins.get(int(f.target[1]))  # type: ignore[arg-type]
                    if tp is not None and tp.role in ("PWR_HIGH_I",):
                        power = True
                    else:
                        signal = True
            elif p.cls in ("PASSIVE", "SOURCE") + NO_TILE:
                signal = signal or p.cls in ("PASSIVE",) + NO_TILE
        if pad:
            net.kind = "rail"
        elif power:
            net.kind = "power"
        elif not signal and all(by_ref[r].cls in ("SIM_ONLY", "OFFBOARD", "PARASITIC", "SOURCE", "ABSORBED") or
                                (by_ref[r].cls == "TILE" and by_ref[r].assignment and
                                 by_ref[r].assignment.functions[i] is None) for r, i in net.pins):
            net.kind = "virtual"
        if net.kind in ("rail", "power"):
            v = rail_voltages.get(net.name.lower())
            if v is None:
                for m in net.members:
                    v = guess_rail_voltage(m)
                    if v is not None:
                        break
            if v is None:
                # a DC source straight onto the net
                for ref, i in net.pins:
                    p = by_ref[ref]
                    if p.kind == "V" and p.cls == "SOURCE":
                        lf = next(x for x in flat.leaves if x.ref == ref)
                        rest = lf.line.split(None, 3)[3] if len(lf.line.split(None, 3)) > 3 else ""
                        dc = _source_dc(rest)
                        if dc is not None:
                            v = dc if i == 0 else -dc
            net.voltage = v

    # ---- supply conditioning: passives whose every end is a rail / power / ground net and touch a rail ----
    for p in parts:
        if p.cls != "PASSIVE" or p.override:
            continue
        kinds = {nets[node_net[n]].kind for n in p.nodes}
        if "rail" in kinds and kinds <= {"rail", "power", "ground"}:
            rail_net = next(nets[node_net[n]] for n in p.nodes if nets[node_net[n]].kind == "rail")
            only_pads = all(
                (by_ref[r].cls in ("TILE",) and by_ref[r].assignment and by_ref[r].assignment.functions[i]
                 and TILE_PIN_MAPS[by_ref[r].tile].fn(by_ref[r].assignment.functions[i]).target[0] == "pad")  # type: ignore[union-attr]
                or by_ref[r].cls in ("PASSIVE", "PARASITIC", "SUPPLY", "SIM_ONLY", "ABSORBED")
                for r, i in rail_net.pins
            )
            if only_pads:
                p.cls, p.zone = "SUPPLY", None
                p.reason = f"conditions the '{rail_net.name}' supply; the bay rails provide it on the bench"

    # ---- power-net levels: across shunts (same DC level) and on switch nodes (VIN) ----
    for _ in range(3):
        for t in parts:
            if t.cls != "TILE" or not t.tile or not t.assignment:
                continue
            if t.tile == "SHUNT_100MOHM":
                a, b = nets[fn_net(t, "I_IN") or ""] if fn_net(t, "I_IN") else None, nets[fn_net(t, "I_OUT") or ""] if fn_net(t, "I_OUT") else None
                if a and b:
                    if a.voltage is None and b.voltage is not None:
                        a.voltage = b.voltage
                    elif b.voltage is None and a.voltage is not None:
                        b.voltage = a.voltage
            elif t.tile == "TPS5430_BUCK":
                ph, vin = fn_net(t, "PH"), fn_net(t, "VIN")
                if ph and vin and nets[ph].voltage is None:
                    nets[ph].voltage = nets[vin].voltage
    for p in parts:
        if p.cls == "PASSIVE" and p.kind == "R" and not p.override and len(p.nodes) == 2:
            ks = [nets[node_net[n]].kind for n in p.nodes]
            if sorted(ks) == ["ground", "power"]:
                p.cls, p.zone, p.instrument = "OFFBOARD", None, "ELOAD"
                p.reason = "load resistor on a power net; the E-load stands in"

    # ---- rail levels through supply filters (avdd = v5 through 10 R) ----
    for _ in range(3):
        for p in parts:
            if p.cls != "SUPPLY" or len(p.nodes) != 2:
                continue
            a, b = (nets[node_net[n]] for n in p.nodes)
            if a.voltage is None and b.voltage is not None and a.kind == "rail":
                a.voltage = b.voltage
            elif b.voltage is None and a.voltage is not None and b.kind == "rail":
                b.voltage = a.voltage

    # ---- test-fixture passives: hanging off nets that only simulation parts drive ----
    def _live(q: MappedPart, j: int) -> bool:
        if q.cls == "TILE":
            return bool(q.assignment and q.assignment.functions[j])
        return q.cls in NO_TILE + ("OFFBOARD",) or (q.cls == "SOURCE")

    changed = True
    while changed:
        changed = False
        for net in nets.values():
            if net.kind == "ground":
                continue
            ps = [(by_ref[r], i) for r, i in net.pins]
            if any(_live(q, j) for q, j in ps) or not any(q.cls == "SIM_ONLY" for q, _ in ps):
                continue
            for q, _ in ps:
                if q.cls == "PASSIVE" and not q.override:
                    q.cls, q.zone, q.reason = "SIM_ONLY", None, f"test fixture around '{net.name}' (driven only in simulation)"
                    changed = True

    # ---- sources and off-board models: which instrument stands in ----
    for p in parts:
        if p.cls == "SOURCE":
            others = set()
            for n in p.nodes:
                net = nets[node_net[n]]
                for r, j in net.pins:
                    if r != p.ref:
                        q = by_ref[r]
                        if q.cls == "TILE" and q.assignment and q.assignment.functions[j] is None:
                            others.add("SIM_ONLY")
                        elif net.kind != "ground":
                            others.add(q.cls)
            net_kinds = {nets[node_net[n]].kind for n in p.nodes}
            if not others - {"SIM_ONLY", "OFFBOARD", "PARASITIC", "SOURCE"}:
                p.cls, p.reason = "SIM_ONLY", "stimulus for a simulation-only model"
            elif net_kinds & {"rail", "power"}:
                p.instrument, p.reason = "SUPPLY", "bench supply / bay rail"
            elif p.kind == "I":
                p.instrument, p.reason = "DMM_SMU", "SMU forces the current"
            else:
                rest = next(x for x in flat.leaves if x.ref == p.ref).line
                p.instrument = "AWG" if _WAVE.search(rest) else "DMM_SMU"
                p.reason = "AWG plays the waveform" if p.instrument == "AWG" else "SMU forces the DC level"
        elif p.cls == "OFFBOARD" and p.instrument is None:
            low = (p.label + " " + p.ref).lower()
            if re.search(r"fan|motor|bldc|load|lamp|heater|speaker|led", low):
                p.instrument = "ELOAD"
            elif re.search(r"photo|^pd|current", low):
                p.instrument = "DMM_SMU"
            else:
                p.instrument = "AWG"

    # ---- zones for blank parts ----
    for p in parts:
        if p.cls not in NO_TILE or p.zone:
            continue
        hint = p.label + " " + p.ref
        if _ZONE_POWER.search(hint):
            p.zone = "POWER"
        elif _ZONE_DIGITAL.search(hint):
            p.zone = "DIGITAL"
        else:
            kinds = {nets[node_net[n]].kind for n in p.nodes}
            p.zone = "POWER" if "power" in kinds else "ANALOG"

    # ---- signal directions (for cutting at driven nodes and keeping loops whole) ----
    for p in parts:
        p.directions = _directions(p)

    # ---- report ----
    for p in parts:
        if p.cls == "TILE" and p.assignment and p.assignment.virtual:
            issues.append(ImportIssue(
                "info", f"{p.ref} ({p.tile}): pins {', '.join(p.assignment.virtual)} have no tile pin; "
                "they stay in simulation (data over a bus, or a physical stimulus).", p.ref))
        if p.cls == "BLANK":
            issues.append(ImportIssue("warning", f"{p.ref} ({p.label}): {p.reason}. Queued for a blank tile ({p.zone}).", p.ref))
        elif p.cls == "SKIPPED":
            issues.append(ImportIssue("warning", f"{p.ref} ({p.label}): {p.reason.rstrip('.')}.", p.ref))
    for net in nets.values():
        if net.kind == "rail" and net.voltage is None:
            issues.append(ImportIssue(
                "warning", f"Rail '{net.name}': voltage not known from its name or a source; set it before placing.",
                net.name))

    dm = DesignMap(design=design, flat=flat, parts=parts, nets=nets, node_net=node_net, issues=issues)
    return dm


def _directions(p: MappedPart) -> List[str]:
    out: List[str] = []
    for i, pin in enumerate(p.pins):
        if p.cls == "TILE" and p.assignment and p.tile:
            fn = p.assignment.functions[i] if i < len(p.assignment.functions) else None
            if fn is None:
                out.append("virtual")
                continue
            f = TILE_PIN_MAPS[p.tile].fn(fn)
            if f is None or f.target[0] == "pad":
                out.append("supply")
                continue
            tp = TILE_LIBRARY[p.tile].pins.get(int(f.target[1]))  # type: ignore[arg-type]
            role = tp.role if tp else "ANALOG_IO"
            if p.tile in ("RP2040_XIAO", "ESP32C3_MINI"):
                # MCU pins: direction from the signal name
                low = pin.lower()
                if re.search(r"pwm|out|en|tx|mosi|sck|cs|scl", low):
                    out.append("out")
                elif re.search(r"tach|in|rx|miso|adc|sense", low):
                    out.append("in")
                else:
                    out.append("bidir")
                continue
            if role in ("ANALOG_OUT", "DIG_OUT"):
                out.append("out")
            elif role in ("ANALOG_IN", "DIG_IN", "CTRL_FB"):
                out.append("in")
            elif role == "PWR_HIGH_I":
                out.append("out" if fn in ("PH", "L_OUT", "I_OUT") else "in")
            else:
                out.append("bidir")
            continue
        if p.cls in NO_TILE + ("OFFBOARD", "SIM_ONLY") and p.kind == "X":
            low = pin.lower()
            if re.search(r"^(out|o|vout|y|q)|out$|^code|^tach", low):
                out.append("out")
            elif re.search(r"^(in|inp|inn|vin|a|en|ena|ctrl|pwm)|in$|^t_|^lux|_in$", low):
                out.append("in")
            elif re.search(r"vdd|vcc|gnd|vss|vee|vs$|vh$|vl$|vdrv", low):
                out.append("supply")
            else:
                out.append("bidir")
            continue
        out.append("bidir")
    return out
