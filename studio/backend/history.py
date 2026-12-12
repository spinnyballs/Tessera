"""Undo / redo history for Studio edits (board, pin labels, imported design).

The daemon owns all Studio state, so undo lives here and not in the browser: every client sees the
same history, and an undo passes the same interlocks as the edit it reverts.

Each entry keeps a snapshot of the state *before* the edit, limited to the domains the edit touches:

* ``board``  - bench configuration: board profile, seated tiles, rails/OCP, nets and their routes,
  pin labels, bench supply, and which preset/design is on the board.
* ``labels`` - pin labels only (a subset of ``board``); renames are display only, so they can be
  undone while the bench is energized, like the rename itself.
* ``calibration`` - the board's measured fabric resistance (virtual_bench/calibration.py). Kept in
  its own store, not in project files; undoing a table load also rewrites the stored file.
* ``design`` - the imported design workspace: part classes, rail voltages, placement, Sub-CCT split,
  evaluation/recombination results and registered project tiles.

Undoing an entry swaps its snapshot for a fresh one of the same domains, so redo is the same
operation in the other direction. State outside an entry's domains is left alone: undoing a rail
change does not throw away an evaluation that finished after it.

What is never recorded: energize, de-energize, E-STOP and its clear, simulations and instrument
captures, and routing on its own (routes are derived from the nets and come back with them).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, List, Optional

#: Entries kept per stack; the oldest are dropped first.
HISTORY_LIMIT = 100

ALL_DOMAINS: FrozenSet[str] = frozenset({"board", "design"})

#: What Studio does not undo, shown next to the Undo/Redo buttons.
NOT_UNDOABLE = (
    "Energize, de-energize and E-STOP are not undoable; nor are simulations and instrument runs."
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class HistoryEntry:
    label: str
    domains: FrozenSet[str]
    #: The edit was allowed while energized (pin renames, design-only edits), so its undo is too.
    live_ok: bool
    snapshot: Dict[str, Any]
    at: str = field(default_factory=_now_iso)

    def public(self) -> Dict[str, Any]:
        return {"label": self.label, "domains": sorted(self.domains), "live_ok": self.live_ok, "at": self.at}


@dataclass
class _Group:
    label: str
    snapshot: Dict[str, Any]
    dirty: bool = False
    live_ok: bool = True


class History:
    """Two stacks of :class:`HistoryEntry` plus an optional open group (one entry for many edits)."""

    def __init__(self, limit: int = HISTORY_LIMIT) -> None:
        self.limit = limit
        self.undo_stack: List[HistoryEntry] = []
        self.redo_stack: List[HistoryEntry] = []
        self._group: Optional[_Group] = None

    # -------------------------------------------------------------- recording
    def push(self, label: str, domains: FrozenSet[str], snapshot: Dict[str, Any], *, live_ok: bool = False) -> None:
        """Record an edit that just succeeded. A new edit clears the redo stack."""
        if self._group is not None:
            self._group.dirty = True
            self._group.live_ok = self._group.live_ok and live_ok
            return
        self.undo_stack.append(HistoryEntry(label, frozenset(domains), live_ok, snapshot))
        del self.undo_stack[: -self.limit]
        self.redo_stack.clear()

    @property
    def group_open(self) -> bool:
        return self._group is not None

    def begin_group(self, label: str, snapshot: Dict[str, Any]) -> None:
        """Fold every edit until :meth:`end_group` into one entry (e.g. opening a project)."""
        self.end_group()
        self._group = _Group(label, snapshot)

    def end_group(self) -> bool:
        """Close the open group; returns True when it recorded an entry."""
        g, self._group = self._group, None
        if g is None or not g.dirty:
            return False
        self.push(g.label, ALL_DOMAINS, g.snapshot, live_ok=False)
        return True

    def clear(self) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._group = None

    # -------------------------------------------------------------- view
    def summary(self, *, energized: bool = False, sim_busy: bool = False, depth: int = 10) -> Dict[str, Any]:
        """What the Undo/Redo buttons need: labels (newest first) and why the next step is blocked."""
        return {
            "can_undo": bool(self.undo_stack),
            "can_redo": bool(self.redo_stack),
            "undo": [e.public() for e in reversed(self.undo_stack[-depth:])],
            "redo": [e.public() for e in reversed(self.redo_stack[-depth:])],
            "undo_count": len(self.undo_stack),
            "redo_count": len(self.redo_stack),
            "undo_blocked": self.blocked_reason(self.undo_stack[-1], "undo", energized, sim_busy) if self.undo_stack else None,
            "redo_blocked": self.blocked_reason(self.redo_stack[-1], "redo", energized, sim_busy) if self.redo_stack else None,
            "grouping": self._group.label if self._group else None,
            "not_undoable": NOT_UNDOABLE,
        }

    @staticmethod
    def blocked_reason(entry: HistoryEntry, verb: str, energized: bool, sim_busy: bool) -> Optional[str]:
        if energized and not entry.live_ok:
            return (
                f"Can't {verb} “{entry.label}” while the bench is energized. "
                f"De-energize first, then {verb}."
            )
        if sim_busy and "design" in entry.domains:
            return (
                f"Can't {verb} “{entry.label}” while a simulation is running on the design. "
                "Wait for it to finish or cancel it."
            )
        return None
