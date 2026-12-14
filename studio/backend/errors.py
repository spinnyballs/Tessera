"""Structured API errors: what was refused, why, how to fix it, and what on the board it is about.

Every refused request still carries the plain ``detail`` string (older clients and scripts read
it), plus an ``error`` object Studio uses to show a dialog with a suggested fix, a one-click
action (De-energize, Cancel the simulation, ...) and a "show on board" highlight::

    {"detail": "...",
     "error": {"code": "INTERLOCK_ENERGIZED", "title": "...", "message": "...", "hint": "...",
               "refs": {"bays": ["A1"], "pins": ["A1.P3"], "nets": ["VOUT"]},
               "actions": [{"id": "de_energize", "label": "De-energize"}],
               "blocking": true}}

``blocking`` marks refusals caused by bench state (live rails, a running simulation) rather than
by the request itself; Studio shows those as a dialog instead of a banner.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import HTTPException

from virtual_bench.bench_api import InterlockError
from virtual_bench.deck_runner import DeckRunError

from .simulated import SimBusyError, SimCancelledError


class StudioHTTPError(HTTPException):
    """An HTTPException whose JSON body also carries the structured ``error`` object."""

    def __init__(self, status_code: int, detail: str, error: Dict[str, Any], headers: Optional[Dict[str, str]] = None):
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.error = error


def _refs(bays: Optional[List[str]] = None, pins: Optional[List[str]] = None, nets: Optional[List[str]] = None) -> Dict[str, List[str]]:
    return {"bays": [b for b in (bays or []) if b], "pins": [p for p in (pins or []) if p], "nets": [n for n in (nets or []) if n]}


def _merge(a: Dict[str, List[str]], b: Dict[str, List[str]]) -> Dict[str, List[str]]:
    return {k: list(dict.fromkeys(a.get(k, []) + b.get(k, []))) for k in ("bays", "pins", "nets")}


# (pattern, code, title, hint, refs-from-match, actions). First match wins.
_VALUE_RULES: List[tuple] = [
    (r"Nothing to (undo|redo)", "NOTHING_TO_{0}", "Nothing to {0}",
     "The history is empty in that direction.", lambda m: _refs(), []),
    (r"Unknown bay '([^']+)'", "UNKNOWN_BAY", "No such bay",
     "That bay is not on this board profile. Pick a bay shown on the floorplan, or switch the board profile.",
     lambda m: _refs(), []),
    (r"Unknown part_id '([^']+)'", "UNKNOWN_PART", "Unknown tile",
     "Drag a tile from the tile library instead; registered project tiles appear there once registered.",
     lambda m: _refs(), []),
    (r"Bay '([^']+)' has no tile", "BAY_EMPTY", "The bay is empty",
     "Seat a tile in the bay first (drag one from the tile library), then rename its pins.",
     lambda m: _refs(bays=[m.group(1)]), []),
    (r"'[^']+' in '([^']+)' has no pin P(\d+)", "INVALID_PIN", "That pin does not exist",
     "Use a pin number the tile has; its pins are listed on the bay card.",
     lambda m: _refs(bays=[m.group(1)], pins=[f"{m.group(1)}.P{m.group(2)}"]), []),
    (r"Rail voltage must be finite", "INVALID_VALUE", "Rail voltage is not a number",
     "Type a voltage in volts, for example 3.3.", lambda m: _refs(), []),
    (r"OCP current_limit_a=.* for (\w+) zone \(allowed \(0, ([\d.]+)A\]\)", "OCP_OUT_OF_RANGE", "Current limit out of range",
     "Set the OCP limit above 0 A and at most {1} A for a {0} bay.", lambda m: _refs(), []),
    (r"Unknown preset '([^']+)'", "UNKNOWN_PRESET", "Unknown preset", "Choose a preset from the Lab presets list.",
     lambda m: _refs(), []),
    (r"Preset '[^']+' needs the '([^']+)' board profile", "PRESET_WRONG_PROFILE", "Preset needs another board",
     "Switch the board profile to '{0}' (the selector above the floorplan), then load the preset again.",
     lambda m: _refs(), []),
    (r"Unknown board profile", "UNKNOWN_PROFILE", "Unknown board profile", "Pick a profile from the board selector.",
     lambda m: _refs(), []),
    (r"No design imported", "NO_DESIGN", "No design imported",
     "Import a SPICE deck or KiCad netlist first (Import… in the header).", lambda m: _refs(), [{"id": "open_import", "label": "Import a design"}]),
    (r"Make tiles for the design first", "DESIGN_NOT_TILED", "Design has no tiles yet",
     "Open Import, check the netlist, press Netlist is correct, then Make tiles.", lambda m: _refs(),
     [{"id": "open_import", "label": "Open Import"}]),
    (r"Check the netlist and confirm it first", "DESIGN_NOT_CONFIRMED", "Netlist not confirmed yet",
     "Open Import, check the parts and nets, then press Netlist is correct.", lambda m: _refs(),
     [{"id": "open_import", "label": "Open Import"}]),
    (r"Split the design into Sub-CCTs first", "DESIGN_NOT_SPLIT", "Design is not split yet",
     "Open the Design tab and press Split into Sub-CCTs.", lambda m: _refs(), [{"id": "open_design", "label": "Open Design tab"}]),
    (r"The partition was made for (\S+); split again", "PARTITION_STALE", "Split is for another board",
     "The Sub-CCTs were split for a different board profile. Split the design again on this board.",
     lambda m: _refs(), [{"id": "open_design", "label": "Open Design tab"}]),
    (r"S(\d+) does not fit the board", "SUBCCT_TOO_BIG", "Sub-CCT does not fit",
     "Split the design into smaller Sub-CCTs, or switch to a board profile with more bays.",
     lambda m: _refs(), [{"id": "open_design", "label": "Open Design tab"}]),
    (r"no analysis line", "DECK_NO_ANALYSIS", "Design has no analysis",
     "Add a .tran or .op line to the deck (or pick analyses in the Evaluate panel) and try again.",
     lambda m: _refs(), []),
    (r"Upload is .* the limit is", "UPLOAD_TOO_BIG", "Upload too large",
     "Leave out large model libraries you do not use, or split the upload.", lambda m: _refs(), []),
    (r"Supply .*outside \[|Supply .*must be a finite|Expected transient", "SUPPLY_INVALID", "Supply setting out of range",
     "Bring the value back inside the range shown next to the field, then Apply.", lambda m: _refs(), []),
    (r"Calibration table is for board profile '([^']+)', but this board is '([^']+)'", "CALIBRATION_WRONG_BOARD",
     "Calibration is for another board",
     "This table was measured on a '{0}' board. Switch the board profile to '{0}' first, or load the table measured on this board.",
     lambda m: _refs(), []),
    (r"Calibration|calibration table|Crosspoint '|Unknown lane '|Unknown switch model", "CALIBRATION_INVALID",
     "Calibration table refused",
     "Fix the value named above (ohms, a lane or crosspoint this board has) and load the table again. "
     "The board keeps routing with its current values.", lambda m: _refs(), []),
    (r"Unknown stacking preset|Stacking paths|stacking policy|dc_feed_paths|max_paths|reserve_global_lanes|Parallel paths must",
     "STACKING_INVALID", "Stacking setting refused",
     "Pick off, dc or all, and use 1 to 4 parallel paths.", lambda m: _refs(), []),
    (r"Unknown net '([^']+)'", "UNKNOWN_NET", "No such net",
     "The net may have been deleted; pick one from the net list.", lambda m: _refs(nets=[m.group(1)]), []),
    (r"No registered project tile '([^']+)'", "PROJECT_TILE_UNKNOWN", "Unknown project tile",
     "Register the tile from the Design tab's project tile panel first.", lambda m: _refs(), [{"id": "open_design", "label": "Open Design tab"}]),
    (r"No loop '([^']+)' in this design needs a project tile", "PROJECT_TILE_NO_LOOP", "No loop to register",
     "Split the design again; only loops listed in the project tile panel can be registered.", lambda m: _refs(), []),
]


def classify_error(exc: Exception, *, bay_id: Optional[str] = None, pin: Optional[str] = None,
                   net_name: Optional[str] = None) -> tuple[int, Dict[str, Any], Optional[Dict[str, str]]]:
    """Map an exception from the backend to (HTTP status, structured error, extra headers).

    ``bay_id``/``pin``/``net_name`` name what the request was about, so the error can point at it
    even when the message does not.
    """
    msg = str(exc)
    ctx = _refs(bays=[bay_id] if bay_id else None, pins=[pin] if pin else None, nets=[net_name] if net_name else None)

    def make(code: str, title: str, hint: str, refs: Optional[Dict[str, List[str]]] = None,
             actions: Optional[List[Dict[str, str]]] = None, blocking: bool = False) -> Dict[str, Any]:
        return {
            "code": code,
            "title": title,
            "message": msg,
            "hint": hint,
            "refs": _merge(refs or _refs(), ctx),
            "actions": actions or [],
            "blocking": blocking,
        }

    if isinstance(exc, SimCancelledError):
        return 409, make("SIM_CANCELLED", "Simulation cancelled", "Nothing was changed. Run it again when you are ready."), {"X-Tessera-Cancelled": "1"}
    if isinstance(exc, SimBusyError):
        return 409, make(
            "SIM_BUSY", "A simulation is already running",
            "Only one ngspice job runs at a time. Wait for it to finish, or cancel it and try again.",
            actions=[{"id": "cancel_sim", "label": "Cancel running simulation"}], blocking=True,
        ), None
    if isinstance(exc, InterlockError) or (isinstance(exc, RuntimeError) and "interlock" in msg.lower()):
        return 409, make(
            "INTERLOCK_ENERGIZED", "Locked while the board is energized",
            "Rails are live, so tiles, rails, nets, routes and supply settings cannot change. "
            "De-energize the bench, make the change, then energize again.",
            actions=[{"id": "de_energize_retry", "label": "De-energize and retry"}, {"id": "de_energize", "label": "De-energize"}],
            blocking=True,
        ), None
    if isinstance(exc, DeckRunError):
        return 422, make(
            "DECK_RUN_FAILED", "ngspice could not run the deck",
            "Read the ngspice message above: a missing .include/.lib file, an unknown model or a syntax "
            "error is the usual cause. Add the missing file to the upload and run again.",
        ), None
    if isinstance(exc, NotImplementedError):
        return 501, make("NOT_SUPPORTED", "Not available on this backend", "This bench backend does not offer that action."), None
    if isinstance(exc, ValueError):
        for pattern, code, title, hint, refs_fn, actions in _VALUE_RULES:
            m = re.search(pattern, msg)
            if m:
                g = m.groups()
                return 400, make(code.format(*(x.upper() for x in g)), title.format(*g), hint.format(*g), refs_fn(m), list(actions)), None
        return 400, make("INVALID_REQUEST", "Request refused", "Check the highlighted values and try again."), None
    if isinstance(exc, RuntimeError) and re.search(r"iverilog|vvp|ngspice.*not found", msg):
        return 500, make("TOOL_MISSING", "Simulator not installed",
                         "Install ngspice and iverilog (see studio/README.md) and restart the daemon."), None
    return 500, make("INTERNAL", "Unexpected daemon error", "This is a bug in the daemon. The event console has the details."), None


def translate_error(exc: Exception, **ctx: Optional[str]) -> StudioHTTPError:
    status, error, headers = classify_error(exc, **ctx)
    return StudioHTTPError(status, str(exc), error, headers)
