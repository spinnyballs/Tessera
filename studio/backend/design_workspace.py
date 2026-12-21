"""The imported design kept by the Studio daemon (ADR-002 pipeline workspace).

One workspace per daemon: the design IR, the user's part-class overrides and rail levels, and the
latest placement. It is saved inside ``*.tessera.json`` (``project.design``) and restored on open,
so the whole pipeline is reproducible from the project file.

An import goes through three stages (docs/research/part-identity-in-eda.md section 6):

``read``       the netlist is parsed only; the user checks it (Simulate as-is works here)
``confirmed``  the user said the netlist is correct
``tiled``      parts are matched to tiles (parts with no tile are SKIPPED, with a warning)

Studio-ising (place, split, evaluate, recombine, project tiles) needs ``tiled``. Workspaces saved
before the stages existed load as ``tiled``.

A saved workspace comes back through a client, so it is trusted for what the user decides (the
design, part classes, rail levels, which part goes in which Sub-CCT) and never for what the daemon
found: the split is checked again, and an evaluation or recombination is kept only when
:mod:`result_ledger` knows it (ADR-005 "Who decides").
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

from virtual_bench.design_ir import Design, parse_kicad_design, parse_spice_design
from virtual_bench.design_map import PART_CLASSES, DesignMap, map_design
from virtual_bench.part_identity import PartFacts
from virtual_bench.partitioner import Partition, check_partition, partition_design
from virtual_bench.placer import Placement, place_parts
from virtual_bench.subcct_deck import SubCctDeck, build_subcct_deck, subcct_placement
from virtual_bench.band_filter import BandSettings, band_rows
from virtual_bench.subcct_eval import evaluate_partition
from virtual_bench.recombine import recombine
from virtual_bench.design_report import design_report
from virtual_bench.loop_local import LoopGroup, find_loop_groups
from virtual_bench.project_tiles import (
    ProjectTileRecord,
    build_sheet,
    build_sheet_markdown,
    check_project_tile,
    latest_record,
    planned_tile_id,
    project_tile_def,
    register_project_tile,
    set_pin_labels,
    set_records,
)
from virtual_bench.spec import BoardSpec, build_board_spec
from virtual_bench.uncertainty import combine

from .result_ledger import ResultLedger

WORKSPACE_FORMAT = "tessera.design_workspace"
WORKSPACE_VERSION = 1

#: The results a workspace carries, and what the user calls them
RESULTS = {"evaluation": "Δ audit", "recombination": "recombined run"}

#: import stages, in order (see the module docstring)
STAGES = ("read", "confirmed", "tiled")
NOT_CONFIRMED = "Check the netlist and confirm it first (Import: Netlist is correct)."
NOT_TILED = "Make tiles for the design first (Import: confirm the netlist, then Make tiles)."


class DesignWorkspace:
    def __init__(self, name: str, design: Design, stage: str = "read", ledger: Optional[ResultLedger] = None) -> None:
        if stage not in STAGES:
            raise ValueError(f"Unknown import stage '{stage}' (one of {', '.join(STAGES)}).")
        #: one line: the name goes into the report, the log and the event console
        self.name = " ".join(name.split()) or "design"
        self.ledger = ledger if ledger is not None else ResultLedger()
        #: what was left out or checked again when the workspace was opened, for the user
        self.notices: List[str] = []
        self.design = design
        #: where the import is: read -> confirmed -> tiled
        self.stage = stage
        self.overrides: Dict[str, str] = {}
        self.rail_voltages: Dict[str, float] = {}
        self.placement: Optional[Placement] = None
        self.partition: Optional[Partition] = None
        self.evaluation: Optional[Dict[str, Any]] = None  # last Sub-CCT evaluation (stage 5)
        self.recombination: Optional[Dict[str, Any]] = None  # last recombined run (stage 6)
        #: ADR-003: loops ride on project tiles (True) or go through the matrix (False)
        self.loop_local: bool = True
        #: ADR-003 §4b: registered project tiles (what their ID chips hold), oldest first
        self.project_tiles: List[ProjectTileRecord] = []
        #: the Δ audit's ripple band filter (band_filter.BandSettings as a dict; inactive = full band).
        #: New designs start at a scope's 20 MHz limit: board decks have no trace inductance, so
        #: nanosecond spikes are beyond the board model (they are still flagged on the row).
        self.band: Dict[str, Any] = BandSettings.from_dict({"default": "scope_20mhz"}).to_dict()
        self._map: Optional[DesignMap] = None

    # ------------------------------------------------------------------ build
    @classmethod
    def from_files(cls, main_name: str, files: Dict[str, str], kind: Optional[str] = None,
                   ledger: Optional[ResultLedger] = None) -> "DesignWorkspace":
        if main_name not in files:
            raise ValueError(f"Main file '{main_name}' is not in the upload.")
        k = kind or ("kicad" if main_name.lower().endswith(".net") else "spice")
        if k == "kicad":
            design = parse_kicad_design(main_name, files[main_name])
        elif k == "spice":
            design = parse_spice_design(main_name, files)
        else:
            raise ValueError(f"Unknown design kind '{kind}' (spice or kicad).")
        name = re.sub(r"\.(cir|sp|spice|subckt|net|ckt)$", "", main_name, flags=re.I) or "design"
        return cls(name, design, ledger=ledger)

    @property
    def tiled(self) -> bool:
        return self.stage == "tiled"

    @property
    def dmap(self) -> DesignMap:
        if not self.tiled:
            raise ValueError(NOT_TILED)
        if self._map is None:
            self._map = map_design(self.design, overrides=self.overrides, rail_voltages=self.rail_voltages)
        return self._map

    # ------------------------------------------------------------------ stages
    def confirm(self) -> None:
        """The user checked the netlist: it may now be turned into tiles. Confirming again is a no-op."""
        if self.stage == "read":
            self.stage = "confirmed"

    def make_tiles(self) -> DesignMap:
        """Match every part to a tile (stage 3). Parts with no tile come out SKIPPED with a warning;
        the per-part overrides (``update_settings``) still apply. Running it again re-matches."""
        if self.stage == "read":
            raise ValueError(NOT_CONFIRMED)
        self.stage = "tiled"
        self._clear_downstream()
        dm = self.dmap
        self.sync_project_tiles()
        return dm

    def reopen(self) -> None:
        """Go back to checking the netlist: tiles, placement and Sub-CCTs are dropped (undo brings them back)."""
        self.stage = "read"
        self._clear_downstream()

    def _clear_downstream(self) -> None:
        self._map = None
        self.placement = None
        self.partition = None
        self.evaluation = None
        self.recombination = None

    def update_settings(self, overrides: Optional[Dict[str, str]] = None,
                        rail_voltages: Optional[Dict[str, float]] = None) -> None:
        if overrides is not None:
            bad = {k: v for k, v in overrides.items() if v and v.upper() not in PART_CLASSES}
            if bad:
                raise ValueError(f"Unknown part class(es): {bad}. Use one of {', '.join(PART_CLASSES)}.")
            self.overrides = {k: v.upper() for k, v in overrides.items() if v}
        if rail_voltages is not None:
            self.rail_voltages = {k: float(v) for k, v in rail_voltages.items()}
        self._clear_downstream()

    def split(self, spec: BoardSpec, assign: Optional[Dict[str, int]] = None, *, verify: bool = True,
              loop_local: Optional[bool] = None) -> Partition:
        """Auto-partition (``assign`` None) or re-check a manual assignment on the board profile ``spec``."""
        if loop_local is not None:
            self.loop_local = bool(loop_local)
        self.sync_project_tiles()
        if assign:
            before = self.partition.assign if self.partition else {}
            moved = [k for k, v in assign.items() if before.get(k) != int(v)]
            self.partition = check_partition(self.dmap, spec, {k: int(v) for k, v in assign.items()}, verify=verify,
                                             moved=moved, loop_local=self.loop_local)
        else:
            self.partition = partition_design(self.dmap, spec, verify=verify, loop_local=self.loop_local)
        self.evaluation = None
        self.recombination = None
        return self.partition

    def require_tiled(self) -> None:
        if not self.tiled:
            raise ValueError(NOT_TILED)

    def _subcct(self, index: int):
        self.require_tiled()
        if self.partition is None:
            raise ValueError("Split the design into Sub-CCTs first.")
        sc = self.partition.subcct(index)
        if sc is None:
            raise ValueError(f"There is no Sub-CCT S{index} (this partition has {len(self.partition.subccts)}).")
        return sc

    def subcct_placement(self, spec: BoardSpec, index: int) -> Placement:
        if self.partition is not None and self.partition.profile != spec.profile_id:
            raise ValueError(f"The partition was made for {self.partition.profile}; split again for {spec.profile_id}.")
        sc = self._subcct(index)
        pl = subcct_placement(self.dmap, spec, sc)
        if pl.unplaced:
            raise ValueError(f"S{index} does not fit the board: "
                             + "; ".join(f"{u['ref']}: {u['reason']}" for u in pl.unplaced[:4]))
        return pl

    def subcct_deck(self, spec: BoardSpec, index: int, mode: str = "matrix", **kw: Any) -> SubCctDeck:
        self.subcct_placement(spec, index)
        return build_subcct_deck(self.dmap, spec, self._subcct(index), mode=mode, **kw)

    def set_band(self, band: Optional[Dict[str, Any]]) -> None:
        """Keep the ripple band filter (validated); None leaves it as it is."""
        if band is not None:
            self.band = BandSettings.from_dict(band).to_dict()

    def evaluate(self, spec: BoardSpec, *, analyses: Optional[List[str]] = None, subccts: Optional[List[int]] = None,
                 timeout_s: Optional[float] = None, progress: Optional[Callable[[str, int, int], None]] = None,
                 cancel: Any = None, band: Optional[Dict[str, Any]] = None, corners: bool = False) -> Dict[str, Any]:
        """Replay every Sub-CCT's boundary from the whole design and score it (ADR-002 stage 5).

        ``band``: the ripple band filter to keep and use (default: the one kept). ``corners``: also run
        every board deck at the switch corners (ADR-005). ``subccts``: evaluate only these. A Sub-CCT
        left out, or too big for the board, counts as unknown: the run can FAIL the design, not PASS it."""
        self.require_tiled()
        if self.partition is None:
            raise ValueError("Split the design into Sub-CCTs first.")
        if self.partition.profile != spec.profile_id:
            raise ValueError(f"The partition was made for {self.partition.profile}; split again for {spec.profile_id}.")
        if not (analyses or self.design.analyses):
            raise ValueError("The design has no analysis line (.tran or .op) to evaluate with.")
        for i in subccts or []:
            self._subcct(i)
        self.set_band(band)
        part = self.partition
        report = evaluate_partition(self.dmap, spec, part, analyses=analyses, subccts=subccts,
                                    timeout_s=timeout_s, progress=progress, cancel=cancel, band=self.band,
                                    corners=corners)
        left_out = [sc.name for sc in part.subccts if not sc.fits or (subccts and sc.index not in subccts)]
        if left_out:
            report["not_evaluated"] = left_out
        if left_out and report["verdict"] != "N/A":
            scored = [(s["verdict"], s.get("verdict_range")) for s in report["subccts"]]
            report["verdict"], rng = combine([*scored, ("INCONCLUSIVE", ["PASS", "FAIL"])])
            report.pop("verdict_range", None)
            if rng:
                report["verdict_range"] = rng
        self._keep_result("evaluation", report, part)
        return report

    def _keep_result(self, kind: str, result: Dict[str, Any], part: Partition) -> None:
        """Store a result the daemon just computed for ``part`` and put it on the ledger."""
        if self.partition is not part:
            raise ValueError(f"The split changed while the {RESULTS[kind]} was running, so its result was dropped. "
                             "Run it again.")
        setattr(self, kind, result)
        self.ledger.record(kind, result, _basis(self.to_dict()))

    def recombine(self, spec: BoardSpec, *, analyses: Optional[List[str]] = None,
                  timeout_s: Optional[float] = None, progress: Optional[Callable[[str, int, int], None]] = None,
                  cancel: Any = None, band: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Stitch every Sub-CCT, on its own routed board, back into the whole design and score it (stage 6)."""
        self.require_tiled()
        if self.partition is None:
            raise ValueError("Split the design into Sub-CCTs first.")
        if self.partition.profile != spec.profile_id:
            raise ValueError(f"The partition was made for {self.partition.profile}; split again for {spec.profile_id}.")
        if not (analyses or self.design.analyses):
            raise ValueError("The design has no analysis line (.tran or .op) to run.")
        self.set_band(band)
        bs = BandSettings.from_dict(self.band)
        whole = whole_band = None
        ev = self.evaluation
        if ev and (analyses is None or list(analyses) == list(ev.get("analyses") or [])):
            # the Δ audit's whole-design run is reused only when it was measured through the same band
            if not bs.active and not ev.get("band"):
                whole = (ev.get("whole") or {}).get("measurements")
                whole_band = (ev.get("whole") or {}).get("band_measurements") or {}
            elif bs.active and ev.get("band") == bs.to_dict():
                whole = (ev.get("whole") or {}).get("measurements")
                whole_band = (ev.get("whole") or {}).get("band_measurements") or {}
        part = self.partition
        result = recombine(self.dmap, spec, part, whole_measurements=whole,
                           band=self.band if bs.active else None, whole_band=whole_band,
                           analyses=analyses, timeout_s=timeout_s, progress=progress, cancel=cancel)
        self._keep_result("recombination", result, part)
        return result

    def report(self, spec: BoardSpec) -> str:
        return design_report(self.name, self.design, self.dmap, spec, self.partition, self.evaluation,
                             self.recombination)

    def place(self, spec: BoardSpec, refs: Optional[List[str]] = None) -> Placement:
        self.sync_project_tiles()
        self.placement = place_parts(self.dmap, spec, refs, loop_local=self.loop_local)
        return self.placement

    # ------------------------------------------------------------------ project tiles (ADR-003 §4b)
    def loop_groups(self) -> List[LoopGroup]:
        return find_loop_groups(self.dmap)

    def sync_project_tiles(self) -> None:
        """Put this project's registered tiles in the catalog (the bench reads them like any tile)
        and add a planned catalog entry for every loop that has none yet."""
        set_records(self.project_tiles)
        if not self.tiled:
            return
        records = {r.id: r for r in self.project_tiles}
        for r in self.project_tiles:
            g = next((g for g in self.loop_groups() if g.key == r.group), None)
            if g is not None and g.feasible:
                project_tile_def(self.dmap, g, r)
        for g in self.loop_groups():
            if g.feasible and latest_record(g, records) is None:
                project_tile_def(self.dmap, g, None)

    def project_tile_view(self) -> Dict[str, Any]:
        """Build sheet, registration state and pre-power check for every loop that needs a project tile."""
        records = {r.id: r for r in self.project_tiles}
        out = []
        for g in self.loop_groups():
            sheet = build_sheet(self.dmap, g)
            rec = latest_record(g, records) if g.feasible else None
            check = check_project_tile(self.dmap, g, rec) if g.feasible else None
            status = "unavailable" if not g.feasible else ("planned" if rec is None else ("ok" if check and check["ok"] else "mismatch"))
            out.append({**sheet, "status": status, "record": rec.to_dict() if rec else None, "check": check})
        return {"enabled": self.loop_local, "groups": out, "records": [r.to_dict() for r in self.project_tiles]}

    def build_sheet_markdown(self) -> str:
        sheets = [build_sheet(self.dmap, g) for g in self.loop_groups()]
        return build_sheet_markdown(self.name, sheets)

    def register_project_tile(self, group: str, *, values: Optional[Dict[str, float]] = None,
                              height_mm: Optional[float] = None, board: Optional[str] = None,
                              note: str = "") -> ProjectTileRecord:
        g = next((g for g in self.loop_groups() if g.key == group), None)
        if g is None:
            raise ValueError(f"No loop '{group}' in this design needs a project tile.")
        prev = latest_record(g, {r.id: r for r in self.project_tiles})
        rec = register_project_tile(self.dmap, g, values=values, height_mm=height_mm, board=board, note=note,
                                    supersedes=prev.id if prev else None, design=self.name)
        if prev is not None:  # a re-registration keeps the pin labels the old tile carried
            for pin, info in prev.pins.items():
                if info.get("label") and pin in rec.pins:
                    rec.pins[pin]["label"] = info["label"]
        while any(r.id == rec.id for r in self.project_tiles):  # same second, same parts: keep IDs unique
            rec.id = rec.id[:-1] + "0123456789ABCDEF"[(int(rec.id[-1], 16) + 1) % 16]
        self.project_tiles.append(rec)
        self._replace_after_registration()
        return rec

    def set_project_tile_pin_labels(self, tile_id: str, labels: Dict[str, str]) -> ProjectTileRecord:
        """Store pin labels on a registered tile's record (its ID chip); the ID does not change."""
        rec = next((r for r in self.project_tiles if r.id == tile_id), None)
        if rec is None:
            raise ValueError(f"No registered project tile '{tile_id}' in this project.")
        set_pin_labels(rec, labels)
        self.sync_project_tiles()
        return rec

    def remove_project_tile(self, tile_id: str) -> None:
        before = len(self.project_tiles)
        self.project_tiles = [r for r in self.project_tiles if r.id != tile_id]
        if len(self.project_tiles) == before:
            raise ValueError(f"No registered project tile '{tile_id}' in this project.")
        self._replace_after_registration()

    def _replace_after_registration(self) -> None:
        """Placements name the project tile's ID: place again so the board seats the registered tile."""
        self.sync_project_tiles()
        self.placement = None
        if self.partition is not None:
            for sc in self.partition.subccts:
                sc.placement = None

    def check_seated(self, seated: Dict[str, str]) -> List[dict]:
        """Pre-energize check of the project tiles seated on the board (bay -> part ID)."""
        from virtual_bench.spec import TILE_LIBRARY

        records = {r.id: r for r in self.project_tiles}
        groups = {g.key: g for g in self.loop_groups()} if self.tiled else {}
        results = []
        for bay, pid in sorted(seated.items()):
            tdef = TILE_LIBRARY.get(pid)
            if tdef is None or not tdef.project_tile:
                continue
            if tdef.project_tile == "planned":
                key = next((k for k in groups if planned_tile_id(k) == pid), pid)
                results.append({"bay": bay, "tile": pid, "group": key, "ok": False, "code": "PROJECT_TILE_UNREGISTERED",
                                "problems": [f"Bay {bay}: the {key} project tile is planned but not registered. Assemble "
                                             "it from the build sheet, latch it and register it (Design tab, Project tiles)."],
                                "gains": []})
                continue
            rec = records.get(pid)
            if rec is None:
                results.append({"bay": bay, "tile": pid, "group": None, "ok": False, "code": "PROJECT_TILE_UNKNOWN",
                                "problems": [f"Bay {bay}: the ID chip reads {pid}, which is not registered in this project."],
                                "gains": []})
                continue
            if not self.tiled:
                # the design has no loops until tiles are made: "nothing to compare with" is not a pass
                results.append({"bay": bay, "tile": pid, "group": rec.group, "ok": False, "code": "PROJECT_TILE_UNCHECKED",
                                "problems": [f"Bay {bay}: {pid} cannot be checked while the netlist of {self.name} is being "
                                             "checked. Confirm the netlist and make tiles again, or take the tile out."],
                                "gains": []})
                continue
            g = groups.get(rec.group)
            if g is None:
                results.append({"bay": bay, "tile": pid, "group": rec.group, "ok": True, "code": None, "problems": [],
                                "gains": [], "note": "not part of the open design; checked against its own record only"})
                continue
            res = check_project_tile(self.dmap, g, rec)
            results.append({"bay": bay, **res, "code": None if res["ok"] else "PROJECT_TILE_MISMATCH"})
        return results

    # ------------------------------------------------------------------ views
    def netlist(self) -> Dict[str, Any]:
        """The parsed netlist as the user checks it (stage 1): top-level parts and nets, no tiles."""
        parts = []
        nets: Dict[str, List[str]] = {}
        for e in self.design.elements:
            facts = PartFacts(ref=e.ref, value=e.value, lib_part=e.lib_part, model=e.model or "",
                              footprint=e.footprint, description=e.description, fields=dict(e.fields),
                              pin_count=len(e.nodes))
            pins = e.pin_names or e.pin_numbers
            for i, n in enumerate(e.nodes):
                pin = (e.pin_numbers[i] if i < len(e.pin_numbers) and e.pin_numbers[i] else
                       (e.pin_names[i] if i < len(e.pin_names) and e.pin_names[i] else str(i + 1)))
                nets.setdefault(n, []).append(f"{e.ref}.{pin}")
            parts.append({
                "ref": e.ref,
                "kind": e.kind,
                "value": e.value or (e.model or e.rest).strip(),
                "model": e.model,
                "footprint": e.footprint,
                "lib_part": e.lib_part,
                "description": e.description,
                "mpn": facts.mpn,
                "manufacturer": facts.manufacturer,
                "skus": [list(s) for s in facts.skus],
                "pins": len(e.nodes),
                "pin_names": list(pins),
                "nodes": list(e.nodes),
            })
        net_rows = [{"name": n, "ground": self.design.is_ground(n), "pins": members}
                    for n, members in sorted(nets.items(), key=lambda kv: (not self.design.is_ground(kv[0]), kv[0].lower()))]
        return {"parts": parts, "nets": net_rows}

    def view(self) -> Dict[str, Any]:
        base = {
            "name": self.name,
            "stage": self.stage,
            "summary": self.design.summary(),
            "netlist": self.netlist(),
            "overrides": dict(self.overrides),
            "rail_voltages": dict(self.rail_voltages),
        }
        if not self.tiled:
            return {**base, "report": [r.to_dict() for r in self.design.report], "map": None, "placement": None,
                    "partition": None, "evaluation": None, "recombination": None,
                    "band": dict(self.band), "band_rows": []}
        dm = self.dmap
        return {
            **base,
            "report": [r.to_dict() for r in self.design.report] + [i.to_dict() for i in dm.issues],
            "map": dm.to_dict(),
            "placement": self.placement.to_dict() if self.placement else None,
            "partition": self.partition.to_dict() if self.partition else None,
            "evaluation": self.evaluation,
            "recombination": self.recombination,
            "project_tiles": self.project_tile_view(),
            "band": dict(self.band),
            # PP/RMS .meas rows the band filter applies to (the Δ audit's per-row choices)
            "band_rows": [r.name for r in band_rows(self.design.to_spice())],
        }

    def deck(self) -> str:
        return self.design.to_spice()

    # ------------------------------------------------------------------ persistence
    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": WORKSPACE_FORMAT,
            "version": WORKSPACE_VERSION,
            "name": self.name,
            "stage": self.stage,
            "design": self.design.to_dict(),
            "overrides": dict(self.overrides),
            "rail_voltages": dict(self.rail_voltages),
            "placement": self.placement.to_dict() if self.placement else None,
            "partition": self.partition.to_dict() if self.partition else None,
            "evaluation": self.evaluation,
            "recombination": self.recombination,
            "loop_local": self.loop_local,
            "project_tiles": [r.to_dict() for r in self.project_tiles],
            "band": dict(self.band),
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any], ledger: Optional[ResultLedger] = None) -> "DesignWorkspace":
        """Open a saved workspace; :attr:`notices` says what was not taken over from it."""
        if d.get("format") != WORKSPACE_FORMAT:
            raise ValueError("Not a Tessera design workspace (missing format 'tessera.design_workspace').")
        if int(d.get("version", 0)) > WORKSPACE_VERSION:
            raise ValueError(f"Design workspace version {d.get('version')} is newer than this Studio reads.")
        # saved before the import stages existed: those designs were already turned into tiles
        stage = str(d.get("stage") or "tiled")
        ws = cls(str(d.get("name", "design")), Design.from_dict(d["design"]), stage=stage, ledger=ledger)
        ws.overrides = {k: str(v) for k, v in (d.get("overrides") or {}).items()}
        ws.rail_voltages = {k: float(v) for k, v in (d.get("rail_voltages") or {}).items()}
        ws.loop_local = bool(d.get("loop_local", True))
        try:
            ws.set_band(d.get("band"))
        except ValueError:
            pass  # a hand-edited band that does not validate: keep the full band
        ws.project_tiles = [ProjectTileRecord.from_dict(r) for r in d.get("project_tiles") or []]
        ws.sync_project_tiles()
        if not ws.tiled:
            return ws
        if d.get("placement"):
            ws.placement = Placement.from_dict(d["placement"])
        if d.get("partition"):
            ws._restore_split(d["partition"])
            ws._restore_results(d)
        return ws

    def _restore_split(self, saved: Dict[str, Any]) -> None:
        """Take the saved assignment and check it again: whether it fits, routes and passes ERC is
        not the file's to say."""
        try:
            old = Partition.from_dict(saved)
            spec = build_board_spec(old.profile)
            if old.method == "auto" and self.split(spec, verify=old.verified).assign == old.assign:
                return  # Studio still proposes the same split
            self.split(spec, old.assign, verify=old.verified)
        except (KeyError, TypeError, ValueError) as e:
            self.partition = None
            self.notices.append(f"The saved Sub-CCT split could not be used ({e}). Split the design again.")

    def _restore_results(self, d: Dict[str, Any]) -> None:
        """Keep the saved results this Studio computed for exactly this design and split."""
        same_split = self.partition is not None and self.partition.assign == d["partition"].get("assign")
        dropped = []
        for kind, label in RESULTS.items():
            result = d.get(kind)
            if not result:
                continue
            if same_split and self.ledger.knows(kind, result, _basis(d)):
                setattr(self, kind, result)
                # a newer Studio may write the same workspace differently: know it in that form too
                self.ledger.record(kind, result, _basis(self.to_dict()))
            else:
                dropped.append(label)
        if dropped:
            self.notices.append(
                f"Left out the saved {' and '.join(dropped)}: Studio on this computer has no record of computing "
                f"{'them' if len(dropped) > 1 else 'it'} for this design as it is now. Run "
                f"{'them' if len(dropped) > 1 else 'it'} again to get a verdict.")


def _basis(d: Dict[str, Any]) -> Dict[str, Any]:
    """What a result was computed from, read from a workspace dict: the design and the user's choices."""
    part = d["partition"]
    return {"design": d["design"], "overrides": d.get("overrides") or {}, "rail_voltages": d.get("rail_voltages") or {},
            "loop_local": d.get("loop_local", True), "profile": part.get("profile"), "assign": part.get("assign")}
