"""Per-board fabric calibration: measured switch resistance the router and the twin route with.

Lessons from Jumperless (docs/research/jumperless-lessons.md §2.3) and the Georgia Tech SoC FPAA
(docs/research/similar-projects.md §4.3): calibration is measured once per board, kept apart from
user settings (a board reset or a project file never touches it), tagged with the board it was
measured on so a stale table is never applied to the wrong board, and consumed by the compiler,
here the :class:`~virtual_bench.router.AutoRouter`, so every route and every SPICE back-annotation
uses the board's own numbers.

Until a board has been measured (hardware issues #14 fabric self-test and #15 calibration) the
table is empty and every value falls back to the datasheet model in ``spec.SWITCH_MODELS``.

Resolution order for the fabric switch on one graph edge (``endpoint -> bus``):

1. ``hop_r_on["<endpoint>|<bus>"]``: one measured crosspoint, e.g. ``"A1.P4|ABUS3": 71.5``
2. ``lane_r_on["<bus>"]``: every crosspoint onto that lane, e.g. ``"ABUS3": 80.0``
3. ``switch_r_on["<model>"]``: every switch of that model, e.g. ``"CH446Q_PASS": 58.0``
4. the datasheet value in ``SWITCH_MODELS``

Contacts (``POGO_CONTACT``, ``POWER_CONTACT``) and other series parts only take ``switch_r_on``.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .spec import SWITCH_MODELS

__all__ = [
    "BoardCalibration",
    "CalibrationError",
    "CalibrationStore",
    "default_calibration_dir",
    "hop_key",
]

FORMAT = "tessera.calibration"
VERSION = 1

#: Bounds a measured series resistance must fall inside (ohm). Wider than any real switch; it only
#: catches unit mistakes (kOhm typed as ohm, a negative fit) before they reach the router.
R_MIN_OHM = 0.0
R_MAX_OHM = 10_000.0


class CalibrationError(ValueError):
    """A calibration table is malformed or belongs to another board."""


def hop_key(endpoint: str, bus: str) -> str:
    """Key of one crosspoint in ``hop_r_on``: ``"A1.P4|ABUS3"``."""
    return f"{endpoint}|{bus}"


def _check_r(where: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise CalibrationError(f"Calibration value {where} must be a number of ohms, got {value!r}.")
    v = float(value)
    if not (R_MIN_OHM <= v <= R_MAX_OHM):
        raise CalibrationError(f"Calibration value {where} = {v:g} ohm is outside [{R_MIN_OHM:g}, {R_MAX_OHM:g}] ohm.")
    return v


@dataclass
class BoardCalibration:
    """Measured fabric resistance for one physical board (empty = datasheet values)."""

    profile_id: str
    #: Serial of the board the numbers were measured on (``"datasheet"`` for none).
    board_serial: str = "datasheet"
    revision: str = ""
    #: ``datasheet`` (no measurements) or ``measured``.
    source: str = "datasheet"
    measured_at: Optional[str] = None
    notes: str = ""
    switch_r_on: Dict[str, float] = field(default_factory=dict)
    lane_r_on: Dict[str, float] = field(default_factory=dict)
    hop_r_on: Dict[str, float] = field(default_factory=dict)

    # ------------------------------------------------------------------ construction

    @classmethod
    def datasheet(cls, profile_id: str) -> "BoardCalibration":
        return cls(profile_id=profile_id)

    @property
    def is_datasheet(self) -> bool:
        return not (self.switch_r_on or self.lane_r_on or self.hop_r_on)

    @property
    def has_lane_data(self) -> bool:
        """True when lanes or crosspoints differ from each other (the router can then prefer the best)."""
        return bool(self.lane_r_on or self.hop_r_on)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "format": FORMAT,
            "version": VERSION,
            "profile_id": self.profile_id,
            "board_serial": self.board_serial,
            "revision": self.revision,
            "source": "datasheet" if self.is_datasheet else self.source,
            "measured_at": self.measured_at,
            "notes": self.notes,
            "switch_r_on": dict(sorted(self.switch_r_on.items())),
            "lane_r_on": dict(sorted(self.lane_r_on.items())),
            "hop_r_on": dict(sorted(self.hop_r_on.items())),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], *, spec=None, graph=None) -> "BoardCalibration":
        """Parse and validate a table. With ``spec``/``graph``, lanes and crosspoints must exist on that board."""
        if not isinstance(data, dict):
            raise CalibrationError("A calibration table must be a JSON object.")
        fmt = data.get("format", FORMAT)
        if fmt != FORMAT:
            raise CalibrationError(f"Not a calibration table (format {fmt!r}, expected {FORMAT!r}).")
        if int(data.get("version", VERSION)) > VERSION:
            raise CalibrationError(f"Calibration table version {data.get('version')} is newer than this Studio ({VERSION}).")
        profile_id = data.get("profile_id")
        if not isinstance(profile_id, str) or not profile_id:
            raise CalibrationError("Calibration table has no profile_id (which board profile it was measured on).")
        if spec is not None and profile_id != spec.profile_id:
            raise CalibrationError(
                f"Calibration table is for board profile '{profile_id}', but this board is '{spec.profile_id}'. "
                "A table measured on another board is never applied."
            )
        sw: Dict[str, float] = {}
        for name, v in (data.get("switch_r_on") or {}).items():
            if name not in SWITCH_MODELS:
                raise CalibrationError(f"Unknown switch model '{name}' in switch_r_on (known: {sorted(SWITCH_MODELS)}).")
            sw[name] = _check_r(f"switch_r_on['{name}']", v)
        lanes: Dict[str, float] = {}
        for bus, v in (data.get("lane_r_on") or {}).items():
            if graph is not None and bus not in graph:
                raise CalibrationError(f"Unknown lane '{bus}' in lane_r_on: this board has no such bus.")
            lanes[bus] = _check_r(f"lane_r_on['{bus}']", v)
        hops: Dict[str, float] = {}
        for key, v in (data.get("hop_r_on") or {}).items():
            m = re.fullmatch(r"([^|]+)\|([^|]+)", str(key))
            if not m:
                raise CalibrationError(f"Crosspoint key '{key}' must look like 'A1.P4|ABUS3' (endpoint|bus).")
            if graph is not None and not graph.has_edge(m.group(1), m.group(2)):
                raise CalibrationError(f"Crosspoint '{key}' does not exist on this board (no switch from {m.group(1)} to {m.group(2)}).")
            hops[key] = _check_r(f"hop_r_on['{key}']", v)
        cal = cls(
            profile_id=profile_id,
            board_serial=str(data.get("board_serial") or "datasheet"),
            revision=str(data.get("revision") or ""),
            source=str(data.get("source") or "measured"),
            measured_at=data.get("measured_at"),
            notes=str(data.get("notes") or ""),
            switch_r_on=sw,
            lane_r_on=lanes,
            hop_r_on=hops,
        )
        if cal.is_datasheet:
            cal.source = "datasheet"
        elif cal.measured_at is None:
            cal.measured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return cal

    # ------------------------------------------------------------------ lookup

    def switch_r(self, model: str) -> float:
        """Series resistance of one ``model`` switch or contact (ohm)."""
        if model in self.switch_r_on:
            return self.switch_r_on[model]
        return SWITCH_MODELS[model].r_on

    def hop_r(self, model: str, endpoint: str, bus: str) -> float:
        """Resistance of the fabric switch ``model`` that joins ``endpoint`` to ``bus`` (ohm)."""
        k = hop_key(endpoint, bus)
        if k in self.hop_r_on:
            return self.hop_r_on[k]
        if bus in self.lane_r_on:
            return self.lane_r_on[bus]
        return self.switch_r(model)

    def summary(self) -> Dict[str, Any]:
        """Short description for the Studio snapshot."""
        return {
            "profile_id": self.profile_id,
            "board_serial": self.board_serial,
            "revision": self.revision,
            "source": "datasheet" if self.is_datasheet else self.source,
            "measured_at": self.measured_at,
            "switches": len(self.switch_r_on),
            "lanes": len(self.lane_r_on),
            "hops": len(self.hop_r_on),
        }


def default_calibration_dir() -> Path:
    """Where per-board tables live: ``$TESSERA_CALIBRATION_DIR``, else ``~/.tessera/calibration``.

    Outside the repository and outside project files on purpose: calibration belongs to the
    physical board, not to a design, and resetting Studio or opening a project must not erase it.
    """
    env = os.environ.get("TESSERA_CALIBRATION_DIR")
    if env:
        return Path(env)
    return Path.home() / ".tessera" / "calibration"


class CalibrationStore:
    """One JSON file per board profile in a directory of its own."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root is not None else default_calibration_dir()

    def path(self, profile_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", profile_id)
        return self.root / f"{safe}.json"

    def load(self, spec, graph=None) -> BoardCalibration:
        """The stored table for ``spec``'s profile, or datasheet values when there is none.

        A file that does not parse or belongs to another board is ignored (datasheet values are
        used) rather than stopping Studio from starting; :meth:`load_error` says why.
        """
        p = self.path(spec.profile_id)
        self._last_error: Optional[str] = None
        if not p.is_file():
            return BoardCalibration.datasheet(spec.profile_id)
        try:
            return BoardCalibration.from_dict(json.loads(p.read_text(encoding="utf-8")), spec=spec, graph=graph)
        except (OSError, ValueError) as e:
            self._last_error = f"{p}: {e}"
            return BoardCalibration.datasheet(spec.profile_id)

    def load_error(self) -> Optional[str]:
        return getattr(self, "_last_error", None)

    def save(self, cal: BoardCalibration) -> Path:
        """Write ``cal`` (a datasheet table removes the file)."""
        p = self.path(cal.profile_id)
        if cal.is_datasheet:
            if p.exists():
                p.unlink()
            return p
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cal.to_dict(), indent=2) + "\n", encoding="utf-8")
        tmp.replace(p)
        return p
