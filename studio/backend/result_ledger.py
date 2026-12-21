"""The daemon's own record of the results it computed (ADR-005 "Who decides").

A project file carries the Δ audit and the recombined run so they come back when it is reopened.
The file passes through clients, and a client (an agent, a script, a text editor) can write any
verdict it likes into it. So the daemon keeps a fingerprint of every result it computes, together
with the design, split and settings it was computed from, and takes a result back only when that
fingerprint is on record. Changing a verdict, a number, or the design under it changes the
fingerprint.

A list of fingerprints needs no secret key: reading it does not help anyone to forge a result, and
no API call writes to it except by running the simulation.

The ledger is one line per result in ``$TESSERA_RESULTS_LEDGER``, else ``~/.tessera/results.ledger``.
It belongs to this computer: a project opened on another one is evaluated again there.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Set

from .logs import get_logger

log = get_logger("results")


def default_ledger_path() -> Path:
    env = os.environ.get("TESSERA_RESULTS_LEDGER")
    return Path(env) if env else Path.home() / ".tessera" / "results.ledger"


def _plain(v: Any) -> Any:
    """``v`` with every number as a float: a browser saves 5.0 as 5 and -0.0 as 0."""
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v) + 0.0  # -0.0 + 0.0 is 0.0
    return v


def fingerprint(kind: str, result: Any, basis: Any) -> str:
    """SHA-256 over what kind of result it is, the result, and what it was computed from."""
    text = json.dumps(_plain([kind, result, basis]), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ResultLedger:
    """Fingerprints of the results this Studio computed, kept in an append-only text file."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else default_ledger_path()
        self._known: Set[str] = set()

    def _load(self) -> None:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("Could not read the results ledger %s: %s", self.path, e)
            return
        self._known.update(ln.split(None, 1)[0] for ln in lines if ln.strip())

    def knows(self, kind: str, result: Any, basis: Any) -> bool:
        fp = fingerprint(kind, result, basis)
        if fp not in self._known:
            self._load()  # another Studio window on this computer may have added it
        return fp in self._known

    def record(self, kind: str, result: Any, basis: Any) -> None:
        """Remember a result the daemon just computed. If the file cannot be written the result is
        still known until the daemon stops."""
        if self.knows(kind, result, basis):
            return
        fp = fingerprint(kind, result, basis)
        self._known.add(fp)
        when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(f"{fp} {kind} {when}\n")
        except OSError as e:
            log.warning("Could not write the results ledger %s (%s): saved results will not reopen after a restart.",
                        self.path, e)
