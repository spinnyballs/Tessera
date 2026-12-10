"""The imported design kept by the Studio daemon (ADR-002 pipeline workspace).

One workspace per daemon: the design IR, the user's part-class overrides and rail levels, and the
latest placement. It is saved inside ``*.tessera.json`` (``project.design``) and restored on open,
so the whole pipeline is reproducible from the project file.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional

from virtual_bench.design_ir import Design, parse_kicad_design, parse_spice_design
from virtual_bench.design_map import PART_CLASSES, DesignMap, map_design
from virtual_bench.partitioner import Partition, check_partition, partition_design
from virtual_bench.placer import Placement, place_parts
from virtual_bench.subcct_deck import SubCctDeck, build_subcct_deck, subcct_placement
from virtual_bench.subcct_eval import evaluate_partition
from virtual_bench.recombine import recombine
from virtual_bench.design_report import design_report
from virtual_bench.spec import BoardSpec

WORKSPACE_FORMAT = "tessera.design_workspace"
WORKSPACE_VERSION = 1


class DesignWorkspace:
    def __init__(self, name: str, design: Design) -> None:
        self.name = name
        self.design = design
        self.overrides: Dict[str, str] = {}
        self.rail_voltages: Dict[str, float] = {}
        self.placement: Optional[Placement] = None
        self.partition: Optional[Partition] = None
        self.evaluation: Optional[Dict[str, Any]] = None  # last Sub-CCT evaluation (stage 5)
        self.recombination: Optional[Dict[str, Any]] = None  # last recombined run (stage 6)
        self._map: Optional[DesignMap] = None

    # ------------------------------------------------------------------ build
    @classmethod
    def from_files(cls, main_name: str, files: Dict[str, str], kind: Optional[str] = None) -> "DesignWorkspace":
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
        return cls(name, design)

    @property
    def dmap(self) -> DesignMap:
        if self._map is None:
            self._map = map_design(self.design, overrides=self.overrides, rail_voltages=self.rail_voltages)
        return self._map

    def update_settings(self, overrides: Optional[Dict[str, str]] = None,
                        rail_voltages: Optional[Dict[str, float]] = None) -> None:
        if overrides is not None:
            bad = {k: v for k, v in overrides.items() if v and v.upper() not in PART_CLASSES}
            if bad:
                raise ValueError(f"Unknown part class(es): {bad}. Use one of {', '.join(PART_CLASSES)}.")
            self.overrides = {k: v.upper() for k, v in overrides.items() if v}
        if rail_voltages is not None:
            self.rail_voltages = {k: float(v) for k, v in rail_voltages.items()}
        self._map = None
        self.placement = None
        self.partition = None
        self.evaluation = None
        self.recombination = None

    def split(self, spec: BoardSpec, assign: Optional[Dict[str, int]] = None, *, verify: bool = True) -> Partition:
        """Auto-partition (``assign`` None) or re-check a manual assignment on the board profile ``spec``."""
        if assign:
            before = self.partition.assign if self.partition else {}
            moved = [k for k, v in assign.items() if before.get(k) != int(v)]
            self.partition = check_partition(self.dmap, spec, {k: int(v) for k, v in assign.items()}, verify=verify,
                                             moved=moved)
        else:
            self.partition = partition_design(self.dmap, spec, verify=verify)
        self.evaluation = None
        self.recombination = None
        return self.partition

    def _subcct(self, index: int):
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

    def evaluate(self, spec: BoardSpec, *, analyses: Optional[List[str]] = None, subccts: Optional[List[int]] = None,
                 timeout_s: Optional[float] = None, progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
        """Replay every Sub-CCT's boundary from the whole design and score it (ADR-002 stage 5)."""
        if self.partition is None:
            raise ValueError("Split the design into Sub-CCTs first.")
        if self.partition.profile != spec.profile_id:
            raise ValueError(f"The partition was made for {self.partition.profile}; split again for {spec.profile_id}.")
        if not (analyses or self.design.analyses):
            raise ValueError("The design has no analysis line (.tran or .op) to evaluate with.")
        for i in subccts or []:
            self._subcct(i)
        report = evaluate_partition(self.dmap, spec, self.partition, analyses=analyses, subccts=subccts,
                                    timeout_s=timeout_s, progress=progress)
        self.evaluation = report
        return report

    def recombine(self, spec: BoardSpec, *, analyses: Optional[List[str]] = None,
                  timeout_s: Optional[float] = None) -> Dict[str, Any]:
        """Stitch every Sub-CCT, on its own routed board, back into the whole design and score it (stage 6)."""
        if self.partition is None:
            raise ValueError("Split the design into Sub-CCTs first.")
        if self.partition.profile != spec.profile_id:
            raise ValueError(f"The partition was made for {self.partition.profile}; split again for {spec.profile_id}.")
        if not (analyses or self.design.analyses):
            raise ValueError("The design has no analysis line (.tran or .op) to run.")
        whole = None
        ev = self.evaluation
        if ev and (analyses is None or list(analyses) == list(ev.get("analyses") or [])):
            whole = (ev.get("whole") or {}).get("measurements")
        self.recombination = recombine(self.dmap, spec, self.partition, whole_measurements=whole,
                                       analyses=analyses, timeout_s=timeout_s)
        return self.recombination

    def report(self, spec: BoardSpec) -> str:
        return design_report(self.name, self.design, self.dmap, spec, self.partition, self.evaluation,
                             self.recombination)

    def place(self, spec: BoardSpec, refs: Optional[List[str]] = None) -> Placement:
        self.placement = place_parts(self.dmap, spec, refs)
        return self.placement

    # ------------------------------------------------------------------ views
    def view(self) -> Dict[str, Any]:
        dm = self.dmap
        return {
            "name": self.name,
            "summary": self.design.summary(),
            "report": [r.to_dict() for r in self.design.report] + [i.to_dict() for i in dm.issues],
            "map": dm.to_dict(),
            "overrides": dict(self.overrides),
            "rail_voltages": dict(self.rail_voltages),
            "placement": self.placement.to_dict() if self.placement else None,
            "partition": self.partition.to_dict() if self.partition else None,
            "evaluation": self.evaluation,
            "recombination": self.recombination,
        }

    def deck(self) -> str:
        return self.design.to_spice()

    # ------------------------------------------------------------------ persistence
    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": WORKSPACE_FORMAT,
            "version": WORKSPACE_VERSION,
            "name": self.name,
            "design": self.design.to_dict(),
            "overrides": dict(self.overrides),
            "rail_voltages": dict(self.rail_voltages),
            "placement": self.placement.to_dict() if self.placement else None,
            "partition": self.partition.to_dict() if self.partition else None,
            "evaluation": self.evaluation,
            "recombination": self.recombination,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "DesignWorkspace":
        if d.get("format") != WORKSPACE_FORMAT:
            raise ValueError("Not a Tessera design workspace (missing format 'tessera.design_workspace').")
        if int(d.get("version", 0)) > WORKSPACE_VERSION:
            raise ValueError(f"Design workspace version {d.get('version')} is newer than this Studio reads.")
        ws = cls(str(d.get("name", "design")), Design.from_dict(d["design"]))
        ws.overrides = {k: str(v) for k, v in (d.get("overrides") or {}).items()}
        ws.rail_voltages = {k: float(v) for k, v in (d.get("rail_voltages") or {}).items()}
        if d.get("placement"):
            ws.placement = Placement.from_dict(d["placement"])
        if d.get("partition"):
            ws.partition = Partition.from_dict(d["partition"])
            ev = d.get("evaluation")
            if isinstance(ev, dict) and ev.get("format") == "tessera.evaluation" and ev.get("profile") == ws.partition.profile:
                ws.evaluation = ev
            rc = d.get("recombination")
            if isinstance(rc, dict) and rc.get("format") == "tessera.recombination" and rc.get("profile") == ws.partition.profile:
                ws.recombination = rc
        return ws
