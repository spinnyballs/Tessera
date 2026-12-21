"""Capture the JSON fixtures the Studio frontend tests run against.

The fixtures are real responses from the simulated BenchBackend (the same daemon Studio
talks to), so the tests exercise the UI with the data shapes the backend really sends.

    python studio/web/scripts/capture_fixtures.py           # rewrite the fixtures
    python studio/web/scripts/capture_fixtures.py --check   # CI: fail if the backend's
                                                             # response shapes drifted

`--check` compares the structure (keys and value types), not the values, so it does not
flag timestamps or numeric changes, only fields that were added, removed or retyped.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from fastapi.testclient import TestClient  # noqa: E402

from studio.backend.app import create_app  # noqa: E402
from studio.backend.security import SecurityConfig  # noqa: E402
from studio.backend.simulated import SimulatedBackend  # noqa: E402

OUT = REPO / "studio" / "web" / "src" / "test" / "fixtures"
DUAL_FAN = REPO / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"
SENSOR_NODE = REPO / "virtual-bench" / "tests" / "fixtures" / "sensor_node.net"


def _client() -> TestClient:
    app = create_app(
        # fresh stores: fixtures never pick up a developer's measured board or add to their results ledger
        SimulatedBackend(load_default_preset=False, board_profile="tessera-24",
                         calibration_dir=Path(tempfile.mkdtemp(prefix="tessera-cal-")),
                         results_ledger=Path(tempfile.mkdtemp(prefix="tessera-ledger-")) / "results.ledger"),
        serve_static=False,
        security=SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token=""),
    )
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _ok(r) -> Dict[str, Any]:
    assert r.status_code == 200, f"{r.request.method} {r.request.url}: {r.status_code} {r.text[:400]}"
    return r.json()


def _state(c: TestClient) -> Dict[str, Any]:
    s = _ok(c.get("/api/state"))
    s["recent_events"] = s.get("recent_events", [])[-5:]  # keep fixtures small
    return s


def capture() -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    c = _client()
    out["catalog"] = _ok(c.get("/api/catalog"))
    out["state-empty"] = _state(c)

    # A preset with a deliberate ERC fault: Energize must stay blocked.
    _ok(c.post("/api/presets/erc_fault_demo"))
    out["state-erc-fault"] = _state(c)

    # A clean bench: routed, ERC passes, ready to energize; then live; then E-STOP.
    _ok(c.post("/api/presets/opamp_feedback_lab"))
    out["state-ready"] = _state(c)
    _ok(c.post("/api/energize"))
    out["state-energized"] = _state(c)
    _ok(c.post("/api/estop", json={"reason": "operator_estop"}))
    out["state-estop"] = _state(c)
    _ok(c.post("/api/estop/clear"))
    _ok(c.post("/api/reset"))
    # A reference divider fed by the DMM/SMU over the matrix (the PR 80 shape): stacked on two
    # paths by the default policy, and flagged FORCE_SENSE_SHARED with its fix options.
    for bay in ("A1", "A2"):
        _ok(c.post("/api/tiles", json={"bay_id": bay, "part_id": "PT_S4"}))
    _ok(c.post("/api/nets", json={"name": "V3V3", "endpoints": [["DMM_SMU", "OUT"], ["A1", 7], ["A2", 7]],
                                  "max_voltage_v": 3.3}))
    out["state-force-sense"] = _state(c)
    _ok(c.post("/api/reset"))

    # Staged import of a small KiCad board: netlist read only, then tiles made (a bare RP2040 with
    # a module substitute and a flash chip with no tile come out SKIPPED).
    net = {"sensor_node.net": SENSOR_NODE.read_text(encoding="utf-8")}
    out["design-read"] = _ok(c.post("/api/design/import", json={"main": "sensor_node.net", "files": net}))["design"]
    _ok(c.post("/api/design/confirm", json={}))
    out["design-tiles"] = _ok(c.post("/api/design/tiles"))["design"]
    _ok(c.delete("/api/design"))

    # Import pipeline on the dual-fan reference design (ADR-002) with ADR-003 project tiles.
    files = {"dual_fan_demo.cir": DUAL_FAN.read_text(encoding="utf-8")}
    _ok(c.post("/api/design/import", json={"main": "dual_fan_demo.cir", "files": files, "make_tiles": True}))
    # its LDOs, fan drivers and level shifter have no tile: the reference reserves blank-tile bays for them
    blanks = {r: "BLANK" for r in ("XLDO1", "XLDO3", "XDRV1", "XDRV2", "XLS")}
    out["design-imported"] = _ok(c.post("/api/design/settings", json={"overrides": blanks}))["design"]
    out["design-partitioned"] = _ok(c.post("/api/design/partition", json={}))["design"]
    # XINA built with the wrong gain resistor: registered, but its loop check fails.
    out["design-mismatch"] = _ok(
        c.post("/api/design/project-tiles", json={"group": "XINA", "values": {"XINA.RG": 330.0}, "height_mm": 12})
    )["design"]
    return out


def shape(v: Any) -> Any:
    """Structure of a JSON value: dict keys recurse, lists use the union of their items' shapes."""
    if isinstance(v, dict):
        return {k: shape(x) for k, x in sorted(v.items())}
    if isinstance(v, list):
        merged: Any = None
        for x in v:
            s = shape(x)
            if isinstance(s, dict) and isinstance(merged, dict):
                merged = {**merged, **s}
            elif merged is None:
                merged = s
        return [merged] if merged is not None else []
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "number"
    if v is None:
        return "null"
    return type(v).__name__


def _diff(a: Any, b: Any, path: str, out: list) -> None:
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append(f"{path}.{k}: new in the backend")
            elif k not in b:
                out.append(f"{path}.{k}: no longer sent by the backend")
            else:
                _diff(a[k], b[k], f"{path}.{k}", out)
    elif isinstance(a, list) and isinstance(b, list):
        if a and b:
            _diff(a[0], b[0], f"{path}[]", out)
    elif a != b and "null" not in (a, b) and not (isinstance(a, list) or isinstance(b, list)):
        out.append(f"{path}: was {a}, now {b}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="compare shapes with the committed fixtures, write nothing")
    args = ap.parse_args()
    data = capture()
    if args.check:
        problems: list = []
        for name, value in data.items():
            path = OUT / f"{name}.json"
            if not path.exists():
                problems.append(f"{name}.json: missing")
                continue
            _diff(shape(json.loads(path.read_text(encoding="utf-8"))), shape(value), name, problems)
        if problems:
            print("Frontend test fixtures no longer match the backend's responses:")
            for p in problems:
                print("  " + p)
            print("Run: python studio/web/scripts/capture_fixtures.py  (then check the frontend tests still pass)")
            return 1
        print(f"{len(data)} fixtures match the backend's response shapes.")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    for name, value in data.items():
        (OUT / f"{name}.json").write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {name}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
