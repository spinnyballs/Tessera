"""Project tiles: an IC tile and its loop board, assembled once and registered (ADR-003 §4b).

After the digital run, every loop group (:mod:`virtual_bench.loop_local`) needs a project tile:

1. **Build sheet** (:func:`build_sheet`): which universal IC tile, which loop board (a preset cell
   for a known topology, a blade otherwise), every part value with its layer (low-value parts on the
   layer nearest the IC), and what each bay pin carries.
2. **Register** (:func:`register_project_tile`): the user assembles and latches the pair and
   registers it with the values it was built with. The record gets a new tile ID, its height and
   footprint, and the DC gains the bench should measure through its pins. From then on the placer,
   the twin and the robot treat it as one tile (:func:`project_tile_def`).
3. **Check before power** (:func:`check_project_tile`): before ENERGIZE the bench reads the tile's
   ID chip and measures the DC gain from each input pin to the output. A missing record, a tile
   built for another design, or a gain outside the recorded tolerance blocks ENERGIZE.

Changing any part means registering again, which issues a new ID, so old results never point at a
changed tile.

Gains come from a DC nodal solve of the loop alone, with ideal op-amps (open-loop gain ``1e6``),
capacitors open and inductors shorted. An input pin that is an op-amp's ``IN-`` (a virtual
ground, as in a TIA) is driven through a ``100 kOhm`` test resistor from an RC bank.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .design_map import DesignMap
from .loop_local import LoopGroup, _fn_net
from .spec import TILE_LIBRARY, PinDef, TileDef, clean_pin_label, register_tile

__all__ = ["ProjectTileRecord", "planned_tile_id", "project_tile_def", "build_sheet", "register_project_tile",
           "check_project_tile", "loop_gains", "port_names", "set_pin_labels", "TEST_R_OHMS", "DEFAULT_TOL"]

#: Test resistor in front of a virtual-ground input pin (from an RC bank).
TEST_R_OHMS = 100e3
#: Default part tolerance when the design gives none.
DEFAULT_TOL = 0.01
#: The check allows the part tolerance plus this much (ADR-003 §5).
CHECK_MARGIN = 0.02
_OPAMP_GAIN = 1e6
#: Heights for the robot's Z axis (estimates until P1.2 hardware exists).
_IC_TILE_MM = 6.0
_CELL_MM = 4.0
_BLADE_MM = 25.0

_TOPOLOGY_NAMES = {
    "ina_3oa": "3-op-amp instrumentation amplifier",
    "tia": "transimpedance amplifier",
    "inverting": "inverting amplifier",
    "non_inverting": "non-inverting amplifier",
    "integrator": "integrator",
    "custom": "custom loop",
}


def planned_tile_id(key: str) -> str:
    return "PRJ_PLAN_" + re.sub(r"[^A-Za-z0-9]+", "_", key).upper().strip("_")


@dataclass
class ProjectTileRecord:
    """What the ID chip and the project file hold for one assembled project tile."""

    id: str
    group: str
    base_tile: str
    header_class: str
    board: str  # preset_cell | blade
    topology: str
    parts: List[dict]  # {ref, kind, value, tolerance, layer}
    pins: Dict[str, dict]  # bay pin -> {net, role, name, label?}; label is the user's name for the pin
    height_mm: float
    footprint_u: int = 1
    expected: List[dict] = field(default_factory=list)  # {from, to, gain, tol}
    registered_at: str = ""
    design: str = ""
    supersedes: Optional[str] = None
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id, "group": self.group, "base_tile": self.base_tile, "header_class": self.header_class,
            "board": self.board, "topology": self.topology, "parts": [dict(p) for p in self.parts],
            "pins": {k: dict(v) for k, v in self.pins.items()}, "height_mm": self.height_mm,
            "footprint_u": self.footprint_u, "expected": [dict(e) for e in self.expected],
            "registered_at": self.registered_at, "design": self.design, "supersedes": self.supersedes, "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ProjectTileRecord":
        return cls(
            id=str(d["id"]), group=str(d["group"]), base_tile=str(d["base_tile"]),
            header_class=str(d.get("header_class", "")), board=str(d.get("board", "preset_cell")),
            topology=str(d.get("topology", "custom")), parts=[dict(p) for p in d.get("parts", [])],
            pins={str(k): dict(v) for k, v in d.get("pins", {}).items()}, height_mm=float(d.get("height_mm", 0.0)),
            footprint_u=int(d.get("footprint_u", 1)), expected=[dict(e) for e in d.get("expected", [])],
            registered_at=str(d.get("registered_at", "")), design=str(d.get("design", "")),
            supersedes=d.get("supersedes"), note=str(d.get("note", "")),
        )


# ---------------------------------------------------------------------------
# pins and names
# ---------------------------------------------------------------------------


def port_names(dmap: DesignMap, g: LoopGroup) -> Dict[str, str]:
    """Net -> pin name on the project tile (``IN+``, ``IN-``, ``REF``, ``OUT``...)."""
    by_ref = {p.ref: p for p in dmap.parts}
    inp = {a: _fn_net(dmap, by_ref[a], "IN_POS") for a in g.amps}
    inn = {a: _fn_net(dmap, by_ref[a], "IN_NEG") for a in g.amps}
    names: Dict[str, str] = {}
    ins = [n for n, r in g.ports if r == "in"]
    outs = [n for n, r in g.ports if r == "out"]
    refs = [n for n, r in g.ports if r not in ("in", "out")]
    if g.topology == "ina_3oa" and len(ins) == 2:
        # the input stage whose output feeds the difference amp's IN+ side is the INA's IN+
        diff = next(a for a in g.amps if inp[a] not in ins)
        plus_side = None
        for r in g.passives:
            q = by_ref[r]
            ends = {dmap.node_net[x] for x in q.nodes}
            if inp[diff] in ends:
                for a in g.amps:
                    if a != diff and _fn_net(dmap, by_ref[a], "OUT") in ends:
                        plus_side = a
        for n in ins:
            a = next(x for x in g.amps if inp[x] == n)
            names[n] = "IN+" if a == plus_side else "IN-"
    else:
        for k, n in enumerate(ins):
            kind = "-" if n in inn.values() else "+"
            names[n] = f"IN{kind}" if len(ins) == 1 else f"IN{k + 1}{kind}"
    for k, n in enumerate(refs):
        names[n] = "REF" if len(refs) == 1 else f"REF{k + 1}"
    for k, n in enumerate(outs):
        names[n] = "OUT" if len(outs) == 1 else f"OUT{k + 1}"
    return names


def _pins(dmap: DesignMap, g: LoopGroup) -> Dict[str, dict]:
    names = port_names(dmap, g)
    return {str(pin): {"net": net, "role": dict(g.ports)[net], "name": names.get(net, net)}
            for net, pin in sorted(g.pins.items(), key=lambda kv: kv[1])}


def _height(board: str) -> float:
    return _IC_TILE_MM + (_BLADE_MM if board == "blade" else _CELL_MM)


# ---------------------------------------------------------------------------
# DC gains of a loop (nodal analysis, ideal op-amps)
# ---------------------------------------------------------------------------


def loop_gains(dmap: DesignMap, g: LoopGroup, values: Optional[Dict[str, float]] = None) -> List[dict]:
    """DC gain from each input pin to each output pin of the loop, with ``values`` replacing part values.

    Returns ``[{"from": pin name, "to": pin name, "gain": float, "via_test_r": bool}]``."""
    by_ref = {p.ref: p for p in dmap.parts}
    values = values or {}
    names = port_names(dmap, g)
    nets: List[str] = []

    def idx(n: str) -> int:
        if dmap.nets[n].kind in ("ground", "rail"):
            return -1
        if n not in nets:
            nets.append(n)
        return nets.index(n)

    conds: List[Tuple[int, int, float]] = []
    for r in g.passives:
        q = by_ref[r]
        a, b = (idx(dmap.node_net[x]) for x in q.nodes)
        v = values.get(r, q.value)
        if q.kind == "R" and v:
            conds.append((a, b, 1.0 / float(v)))
        elif q.kind == "L":
            conds.append((a, b, 1e6))
        # C: open at DC
    amps: List[Tuple[int, int, int]] = []
    inn_nets = set()
    for a in g.amps:
        q = by_ref[a]
        n_p, n_n, n_o = (_fn_net(dmap, q, f) for f in ("IN_POS", "IN_NEG", "OUT"))
        if n_n:
            inn_nets.add(n_n)
        amps.append((idx(n_p) if n_p else -1, idx(n_n) if n_n else -1, idx(n_o) if n_o else -1))
    for n, _r in g.ports:
        idx(n)
    inputs = [n for n, r in g.ports if r != "out"]
    outputs = [n for n, r in g.ports if r == "out"]
    out: List[dict] = []
    for src in inputs:
        via = src in inn_nets
        n_nodes = len(nets) + (1 if via else 0)
        drive = n_nodes - 1 if via else idx(src)
        size = n_nodes + len(amps) + 1
        A = np.zeros((size, size))
        z = np.zeros(size)

        def stamp(i: int, j: int, gval: float) -> None:
            if i >= 0:
                A[i, i] += gval
            if j >= 0:
                A[j, j] += gval
            if i >= 0 and j >= 0:
                A[i, j] -= gval
                A[j, i] -= gval

        for a_, b_, gval in conds:
            stamp(a_, b_, gval)
        if via:
            stamp(drive, idx(src), 1.0 / TEST_R_OHMS)
        # other inputs held at 0 V: a stiff source to ground on each
        for other in inputs:
            if other != src and not (other in inn_nets):
                stamp(idx(other), -1, 1e9)
        for k, (p_, n_, o_) in enumerate(amps):
            row = n_nodes + k
            if o_ >= 0:
                A[o_, row] += 1.0
                A[row, o_] += 1.0
            if p_ >= 0:
                A[row, p_] -= _OPAMP_GAIN
            if n_ >= 0:
                A[row, n_] += _OPAMP_GAIN
        vs = n_nodes + len(amps)
        A[drive, vs] += 1.0
        A[vs, drive] += 1.0
        z[vs] = 1.0
        A += np.eye(size) * 1e-15
        try:
            x = np.linalg.solve(A, z)
        except np.linalg.LinAlgError:
            continue
        for o in outputs:
            out.append({"from": names.get(src, src), "to": names.get(o, o), "gain": float(x[idx(o)]), "via_test_r": via})
    return out


# ---------------------------------------------------------------------------
# build sheet, tile def, registration, check
# ---------------------------------------------------------------------------


def build_sheet(dmap: DesignMap, g: LoopGroup) -> dict:
    """One build-sheet entry: what to assemble for loop group ``g``."""
    by_ref = {p.ref: p for p in dmap.parts}
    parts = []
    for r in sorted(g.passives, key=lambda r: (g.layers.get(r, 0), r)):
        q = by_ref[r]
        ends = [dmap.node_net[x] for x in q.nodes]
        parts.append({"ref": r, "kind": q.kind, "value": q.value, "tolerance": _tol(q.value, q.kind, g, r),
                      "layer": g.layers.get(r, 0), "between": ends, "label": q.label})
    gains = loop_gains(dmap, g)
    return {
        "group": g.key, "planned_id": planned_tile_id(g.key), "amps": list(g.amps), "base_tile": g.base_tile,
        "base_tile_name": TILE_LIBRARY[g.base_tile].part_name if g.base_tile else None,
        "header_class": g.header_class, "board": g.board, "topology": g.topology,
        "topology_name": _TOPOLOGY_NAMES.get(g.topology, g.topology), "parts": parts, "pins": _pins(dmap, g),
        "internal_nets": list(g.internal_nets), "height_mm": _height(g.board), "footprint_u": 1,
        "expected": [dict(x, tol=_gain_tol(g, dmap)) for x in gains], "feasible": g.feasible, "reason": g.reason,
        "note": ("Low-value parts sit on the layer nearest the IC." if any(v for v in g.layers.values()) else ""),
    }


def _tol(value: Optional[float], kind: str, g: LoopGroup, ref: str) -> float:
    if g.topology == "ina_3oa" and ref.split(".")[-1].upper().startswith("RD"):
        return 0.001  # matched set: ratio matching sets CMRR (ADR-003 §4)
    return DEFAULT_TOL


def _gain_tol(g: LoopGroup, dmap: DesignMap) -> float:
    return 2 * DEFAULT_TOL + CHECK_MARGIN


def _new_id(group: str, parts: Sequence[dict], when: str) -> str:
    h = hashlib.sha1(f"{group}|{when}|{sorted((p['ref'], p.get('value')) for p in parts)}".encode()).hexdigest()
    return "PRJ-" + h[:6].upper()


def register_project_tile(dmap: DesignMap, g: LoopGroup, *, values: Optional[Dict[str, float]] = None,
                          height_mm: Optional[float] = None, board: Optional[str] = None,
                          supersedes: Optional[str] = None, note: str = "", design: str = "",
                          when: Optional[str] = None) -> ProjectTileRecord:
    """Register the assembled tile for ``g``; ``values`` are the values it was built with (default:
    the build sheet's)."""
    if not g.feasible or not g.base_tile:
        raise ValueError(f"{g.key}: no project tile for this loop ({g.reason})")
    sheet = build_sheet(dmap, g)
    values = dict(values or {})
    unknown = set(values) - set(g.passives)
    if unknown:
        raise ValueError(f"{g.key}: not part of this loop: {', '.join(sorted(unknown))}")
    parts = []
    for p in sheet["parts"]:
        v = values.get(p["ref"], p["value"])
        parts.append({"ref": p["ref"], "kind": p["kind"], "value": float(v) if v is not None else None,
                      "tolerance": p["tolerance"], "layer": p["layer"]})
    when = when or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    built = {p["ref"]: p["value"] for p in parts if p["value"] is not None}
    expected = [dict(x, tol=_gain_tol(g, dmap)) for x in loop_gains(dmap, g, built)]
    b = board or g.board
    rec = ProjectTileRecord(
        id=_new_id(g.key, parts, when), group=g.key, base_tile=g.base_tile, header_class=g.header_class, board=b,
        topology=g.topology, parts=parts, pins=sheet["pins"], height_mm=float(height_mm or _height(b)),
        expected=expected, registered_at=when, design=design, supersedes=supersedes, note=note,
    )
    return rec


def project_tile_def(dmap: Optional[DesignMap], g: LoopGroup, record: Optional[ProjectTileRecord] = None) -> TileDef:
    """The catalog entry for ``g``'s project tile (registered, or planned when ``record`` is None),
    added to ``TILE_LIBRARY`` so the bench, router and ERC see it like any tile."""
    assert g.base_tile is not None
    base = TILE_LIBRARY[g.base_tile]
    pins_info = record.pins if record is not None else (_pins(dmap, g) if dmap is not None else {})
    pins: Dict[int, PinDef] = {}
    for n in range(1, 9):
        info = pins_info.get(str(n))
        if info is None:
            pins[n] = PinDef(n, f"NC{n}", "NC", max_v=15.0, min_v=-15.0, est_current_ma=0.0)
            continue
        role = "ANALOG_OUT" if info["role"] == "out" else "ANALOG_IN"
        pins[n] = PinDef(n, re.sub(r"[^A-Za-z0-9_+-]", "_", info["name"]), role, max_v=15.0, min_v=-15.0,  # type: ignore[arg-type]
                         est_current_ma=10.0 if role == "ANALOG_OUT" else 0.1, notes=f"net {info['net']}",
                         label=str(info.get("label", "")))
    pid = record.id if record is not None else planned_tile_id(g.key)
    board = record.board if record is not None else g.board
    status = "registered" if record is not None else "planned (not assembled or registered yet)"
    tile = TileDef(
        part_id=pid, tile_type="1U-Small-IC",
        part_name=f"Project tile {pid}: {base.part_id} + {'blade' if board == 'blade' else 'preset loop cell'} "
                  f"({_TOPOLOGY_NAMES.get(g.topology, g.topology)}, {g.key})",
        preferred_zone="ANALOG", v_supply_min=base.v_supply_min, v_supply_max=base.v_supply_max, pins=pins,
        apriltag_id=900 + int(hashlib.sha1(pid.encode()).hexdigest()[:4], 16) % 99, power_pads=base.power_pads,
        est_supply_ma=base.est_supply_ma, footprint_u=1, header_class=base.header_class,
        amp_channels=base.amp_channels, height_mm=record.height_mm if record is not None else _height(board),
        project_tile=pid if record is not None else "planned",
        description=f"ADR-003 project tile, {status}. Loop parts stay on the tile; only its pins reach the matrix.",
    )
    return register_tile(tile)


def set_pin_labels(record: ProjectTileRecord, labels: Dict[str, str]) -> ProjectTileRecord:
    """Write user pin labels to ``record`` (what the ID chip stores); a blank label clears one.

    Labels are display only, so this keeps the tile ID: nothing electrical changed and old results
    still describe the same tile. Only the tile's connected pins can carry a label."""
    cleaned: Dict[str, str] = {}
    for k, v in labels.items():
        pin = str(int(k))
        if pin not in record.pins:
            raise ValueError(f"{record.id}: pin P{pin} is not connected on this project tile.")
        cleaned[pin] = clean_pin_label(v)
    for pin, text in cleaned.items():
        info = record.pins[pin]
        if text and text != info.get("name"):
            info["label"] = text
        else:
            info.pop("label", None)
    return record


def record_matches(record: ProjectTileRecord, g: LoopGroup) -> bool:
    """A record belongs to ``g`` when it was built for the same loop (same group, IC tile and parts)."""
    return (record.group == g.key and record.base_tile == g.base_tile
            and sorted(p["ref"] for p in record.parts) == sorted(g.passives))


def check_project_tile(dmap: DesignMap, g: LoopGroup, record: Optional[ProjectTileRecord], *,
                       id_read: Optional[str] = None, measured: Optional[List[dict]] = None) -> dict:
    """Pre-energize check of one seated project tile.

    ``id_read`` is what the bench read from the ID chip (default: the record's ID); ``measured``
    the gains it measured (default: the gains of the loop with the record's as-built part values,
    which is what the simulated bench measures). The limits always come from here, never from the
    record: a record travels in project files, and must not set the terms of its own check.
    Returns ``{"ok", "group", "tile", "problems": [...], "gains": [...]}``."""
    problems: List[str] = []
    res = {"group": g.key, "tile": record.id if record else planned_tile_id(g.key), "ok": False,
           "problems": problems, "gains": []}
    if record is None:
        problems.append(f"{g.key}: the project tile is not registered. Assemble it from the build sheet, "
                        "latch it and register it.")
        return res
    chip = id_read if id_read is not None else record.id
    if chip != record.id:
        problems.append(f"{g.key}: the ID chip reads {chip or 'nothing'}, the board expects {record.id}.")
    if not record_matches(record, g):
        problems.append(f"{g.key}: {record.id} was built for a different loop "
                        f"({record.base_tile}, {len(record.parts)} parts); register a new tile.")
        return res
    needed = {(x["from"], x["to"]): x["gain"] for x in loop_gains(dmap, g)}
    by_part = {p["ref"]: p for p in record.parts}
    as_built = {r: p["value"] for r, p in by_part.items() if p.get("value") is not None}
    got = measured if measured is not None else loop_gains(dmap, g, as_built)
    tol = _gain_tol(g, dmap)
    for x in got:
        want = needed.get((x["from"], x["to"]))
        if want is None:
            continue
        err = (x["gain"] - want) / want if want else 0.0
        ok = abs(err) <= tol
        res["gains"].append({"from": x["from"], "to": x["to"], "design": want, "measured": x["gain"],
                             "error": err, "tol": tol, "ok": ok})
        if not ok:
            problems.append(f"{g.key} ({record.id}): gain {x['from']} -> {x['to']} measures {x['gain']:.4g}, "
                            f"the design needs {want:.4g} ({err * 100:+.1f} %, limit ±{tol * 100:.0f} %).")
    by_ref = {p.ref: p for p in dmap.parts}
    for r in g.passives:
        built = by_part.get(r, {}).get("value")
        want = by_ref[r].value
        if built is not None and want and abs(built - want) > _tol(want, by_ref[r].kind, g, r) * abs(want) * 1.0001:
            if not any(r in pr for pr in problems):
                problems.append(f"{g.key} ({record.id}): {r} was built as {built:g}, the design has {want:g}.")
    res["ok"] = not problems
    return res


# ---------------------------------------------------------------------------
# the registered project tiles of the open project (what the bench reads from ID chips)
# ---------------------------------------------------------------------------

_REGISTRY: Dict[str, ProjectTileRecord] = {}


def set_records(records: Sequence[ProjectTileRecord]) -> None:
    """Make ``records`` the registered project tiles (the open project's), replacing the last set."""
    from .spec import unregister_tile

    for pid in list(_REGISTRY):
        if pid not in {r.id for r in records}:
            unregister_tile(pid)
    _REGISTRY.clear()
    for r in records:
        _REGISTRY[r.id] = r


def registered_records() -> Dict[str, ProjectTileRecord]:
    return dict(_REGISTRY)


def latest_record(g: LoopGroup, records: Optional[Dict[str, ProjectTileRecord]] = None) -> Optional[ProjectTileRecord]:
    """The newest registered record built for ``g`` (a re-registration supersedes the older one)."""
    pool = records if records is not None else _REGISTRY
    hits = [r for r in pool.values() if record_matches(r, g)]
    superseded = {r.supersedes for r in hits if r.supersedes}
    live = [r for r in hits if r.id not in superseded] or hits
    return max(live, key=lambda r: r.registered_at) if live else None


def build_sheet_markdown(name: str, sheets: Sequence[dict]) -> str:
    """The build sheet as a printable Markdown page."""
    out = [f"# {name}: project tile build sheet", "",
           "Assemble each tile once: seat the loop board on the IC tile's top header, latch it so the pair "
           "cannot separate or rock, then register it in Studio (Design tab, Project tiles). Low-value parts "
           "go on the layer nearest the IC.", ""]
    for s in sheets:
        out.append(f"## {s['group']}: {s['topology_name']}")
        out.append("")
        if not s.get("feasible", True):
            out.append(f"No project tile: {s.get('reason')}. Its loop parts go through the matrix.")
            out.append("")
            continue
        board = "one preset loop cell" if s["board"] == "preset_cell" else "one blade (upright PCB)"
        out.append(f"- IC tile: **{s['base_tile']}** ({s['header_class']} header), amplifiers {', '.join(s['amps'])}")
        out.append(f"- Loop board: **{board}**, about {s['height_mm']:g} mm tall assembled")
        out.append(f"- Planned tile ID: `{s['planned_id']}` (registration issues the real ID)")
        out.append("")
        out.append("| Part | Value | Tolerance | Layer | Between |")
        out.append("| :-- | --: | --: | --: | :-- |")
        for p in s["parts"]:
            v = _fmt_value(p["value"], p["kind"])
            out.append(f"| {p['ref']} | {v} | ±{p['tolerance'] * 100:g} % | {p['layer']} | {' – '.join(p['between'])} |")
        out.append("")
        out.append("| Bay pin | Carries | Net |")
        out.append("| --: | :-- | :-- |")
        for pin, info in s["pins"].items():
            out.append(f"| P{pin} | {info['name']} | {info['net']} |")
        out.append("")
        if s.get("expected"):
            checks = "; ".join(f"{x['from']} → {x['to']} gain {x['gain']:.4g}" + (" (through 100 kΩ)" if x.get("via_test_r") else "")
                               for x in s["expected"])
            out.append(f"Check before power: {checks}, within ±{s['expected'][0]['tol'] * 100:g} %.")
            out.append("")
    return "\n".join(out) + "\n"


def _fmt_value(v: Optional[float], kind: str) -> str:
    if v is None:
        return "?"
    unit = {"R": "Ω", "C": "F", "L": "H"}.get(kind, "")
    for scale, pre in ((1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")):
        if abs(v) >= scale * 0.999:
            return f"{v / scale:.4g} {pre}{unit}"
    return f"{v:g} {unit}"
