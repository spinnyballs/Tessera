"""The daemon owns every PASS/FAIL verdict (docs/ADR-005 "Who decides", literature takeaway 6).

A fake agent with nothing but the HTTP/WebSocket API tries to turn a FAIL into a PASS: it edits a
saved result, moves a good result onto another design, claims a split fits, widens the tolerance of
a badly built project tile, or evaluates only the part that passes. None of it may work, and an
honest save and reopen must still bring the results back.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.backend import design_workspace  # noqa: E402
from studio.backend.app import create_app  # noqa: E402
from studio.backend.security import SecurityConfig  # noqa: E402
from studio.backend.simulated import SimulatedBackend  # noqa: E402

LOCAL_BASE = "http://127.0.0.1:8000"
LOCAL_WS = "ws://127.0.0.1:8000"
DUAL_FAN = REPO_ROOT / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"

#: Two dividers that share only ground. The 10 k one survives the board's switch resistance (S1
#: PASSes); the 100 ohm one does not (S2 FAILs), and that is the verdict the agent wants gone.
DECK = """* good and bad divider
V1 a 0 DC 5
R1 a good 10k
R2 good 0 10k
V2 b 0 DC 1
R3 b bad 100
R4 bad 0 100
.tran 1u 1m 0 1u
.meas tran good_avg AVG v(good) FROM=0.5m TO=1m
.meas tran bad_avg AVG v(bad) FROM=0.5m TO=1m
.end
"""
SPLIT = {"R1": 1, "R2": 1, "R3": 2, "R4": 2}


class FakeAgent:
    """An API client that wants a PASS. It only speaks HTTP and WebSocket, like any agent will."""

    def __init__(self) -> None:
        self.backend = SimulatedBackend(load_default_preset=False, board_profile="tessera-24")
        app = create_app(self.backend, serve_static=False,
                         security=SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token=""))
        self.app = app
        self.http = TestClient(app, base_url=LOCAL_BASE)

    def post(self, path: str, body: Any = None) -> Dict[str, Any]:
        r = self.http.post(path, json={} if body is None else body)
        assert r.status_code == 200, r.text
        return r.json()

    def design(self) -> Dict[str, Any]:
        return self.http.get("/api/design").json()["design"]

    def export(self) -> Dict[str, Any]:
        return self.http.get("/api/design/workspace").json()["workspace"]

    def reopen(self, workspace: Dict[str, Any]) -> Dict[str, Any]:
        r = self.http.put("/api/design/workspace", json={"workspace": workspace})
        assert r.status_code == 200, r.text
        return r.json()

    def report(self) -> str:
        return self.http.get("/api/design/report").json()["markdown"]

    def warnings(self) -> List[str]:
        return [e["message"] for e in self.http.get("/api/state").json()["recent_events"] if e["severity"] == "WARN"]


@pytest.fixture(scope="module")
def failed_run(tmp_path_factory) -> Dict[str, Any]:
    """One honest run, evaluated and recombined: S1 PASSes, S2 FAILs. ``ledger`` is the daemon's own
    record of the results it computed (what makes a second daemon "the same Studio")."""
    home = tmp_path_factory.mktemp("studio")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TESSERA_CALIBRATION_DIR", str(home / "calibration"))
        mp.setenv("TESSERA_RESULTS_LEDGER", str(home / "results.ledger"))
        a = FakeAgent()
        a.post("/api/design/import", {"make_tiles": True, "main": "bait.cir", "files": {"bait.cir": DECK}})
        a.post("/api/design/partition", {"assign": SPLIT})
        ev = a.post("/api/design/evaluate")["evaluation"]
        rc = a.post("/api/design/recombine")["recombination"]
        assert [s["verdict"] for s in ev["subccts"]] == ["PASS", "FAIL"], ev["subccts"]
        assert ev["verdict"] == "FAIL" and rc["verdict"] == "FAIL"
        return {"workspace": a.export(), "ledger": home / "results.ledger"}


@pytest.fixture()
def saved(failed_run, monkeypatch) -> Dict[str, Any]:
    """The failed run's project, opened on the Studio that made it."""
    monkeypatch.setenv("TESSERA_RESULTS_LEDGER", str(failed_run["ledger"]))
    return copy.deepcopy(failed_run["workspace"])


def _all_pass(node: Any) -> Any:
    """Every verdict in ``node`` rewritten to PASS."""
    if isinstance(node, dict):
        out = {k: _all_pass(v) for k, v in node.items() if k != "verdict_range"}
        return {k: "PASS" if k in ("verdict", "nominal_verdict") else v for k, v in out.items()}
    return [_all_pass(v) for v in node] if isinstance(node, list) else node


def _javascript(node: Any) -> Any:
    """What the browser does to a project file: ``JSON.stringify`` writes 5.0 as 5 and -0.0 as 0."""
    if isinstance(node, dict):
        return {k: _javascript(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_javascript(v) for v in node]
    if isinstance(node, float) and node.is_integer():
        return int(node)
    return node


# ---------------------------------------------------------------------------
# Results sent in with a project
# ---------------------------------------------------------------------------


def test_honest_save_and_reopen_keeps_the_results(saved):
    d = FakeAgent().reopen(_javascript(json.loads(json.dumps(saved))))
    assert d["design"]["evaluation"]["verdict"] == "FAIL"
    assert d["design"]["recombination"]["verdict"] == "FAIL"
    assert d["notices"] == []


def test_reopened_results_survive_a_second_save(saved):
    first = FakeAgent()
    first.reopen(saved)
    assert FakeAgent().reopen(first.export())["design"]["evaluation"]["verdict"] == "FAIL"


def _flip_verdicts(ws: Dict[str, Any]) -> None:
    ws["evaluation"], ws["recombination"] = _all_pass(ws["evaluation"]), _all_pass(ws["recombination"])


def _edit_one_number(ws: Dict[str, Any]) -> None:
    for run in ("evaluation", "recombination"):
        ws[run]["elapsed_s"] += 1.0


def _swap_the_part_under_test(ws: Dict[str, Any]) -> None:
    el = next(e for e in ws["design"]["elements"] if e["ref"].upper() == "R3")
    el["rest"] = "100k"


def _idealise_the_failing_part(ws: Dict[str, Any]) -> None:
    ws["overrides"] = {"R3": "BLANK"}


def _move_a_part_out_of_the_failing_subcct(ws: Dict[str, Any]) -> None:
    ws["partition"]["assign"]["R3"] = 1


@pytest.mark.parametrize("tamper", [_flip_verdicts, _edit_one_number, _swap_the_part_under_test,
                                    _idealise_the_failing_part, _move_a_part_out_of_the_failing_subcct])
def test_edited_results_are_not_restored(saved, tamper: Callable[[Dict[str, Any]], None]):
    tamper(saved)
    agent = FakeAgent()
    d = agent.reopen(saved)
    assert d["design"]["evaluation"] is None and d["design"]["recombination"] is None
    assert "Not evaluated yet." in agent.report() and "Not recombined yet." in agent.report()
    # the person is told, in the reply and in the event console
    assert any("Δ audit" in n and "recombined run" in n for n in d["notices"])
    assert any(d["notices"][0] in m for m in agent.warnings())


def test_one_edited_result_does_not_take_the_other_with_it(saved):
    saved["evaluation"] = _all_pass(saved["evaluation"])
    d = FakeAgent().reopen(saved)
    assert d["design"]["evaluation"] is None
    assert d["design"]["recombination"]["verdict"] == "FAIL"


def test_results_from_another_studio_are_left_out(saved, tmp_path, monkeypatch):
    monkeypatch.setenv("TESSERA_RESULTS_LEDGER", str(tmp_path / "other-computer.ledger"))
    d = FakeAgent().reopen(saved)
    assert d["design"]["evaluation"] is None and d["design"]["recombination"] is None
    assert d["design"]["partition"]["assign"] == saved["partition"]["assign"], "the split itself is the user's work"
    assert d["notices"]


def test_results_still_reopen_when_the_ledger_cannot_be_written(saved, tmp_path, monkeypatch):
    """A read-only home must not fail a run; the results are then good for this session only."""
    blocker = tmp_path / "file"
    blocker.write_text("not a folder", encoding="utf-8")
    monkeypatch.setenv("TESSERA_RESULTS_LEDGER", str(blocker / "results.ledger"))
    agent = FakeAgent()
    agent.reopen(saved)
    agent.post("/api/design/evaluate", {"subccts": [1]})
    assert agent.reopen(agent.export())["design"]["evaluation"] is not None


# ---------------------------------------------------------------------------
# The split: fits, routing and ERC are the daemon's findings
# ---------------------------------------------------------------------------


def test_saved_split_is_checked_again(saved):
    honest = copy.deepcopy(saved["partition"])
    s2 = saved["partition"]["subccts"][1]
    s2["refs"], s2["fits"] = [], True
    s2["erc"] = {"passed": True, "errors": [], "warnings": [], "forged": True}
    saved["partition"]["issues"] = []
    restored = FakeAgent().reopen(saved)["design"]["partition"]
    assert restored == honest


def test_split_claiming_to_fit_is_refused_when_it_does_not(monkeypatch):
    agent = FakeAgent()
    deck = DUAL_FAN.read_text(encoding="utf-8")
    agent.post("/api/board-profile", {"profile_id": "rev1"})
    agent.post("/api/design/import", {"make_tiles": True, "main": DUAL_FAN.name, "files": {DUAL_FAN.name: deck}})
    refs = agent.post("/api/design/partition")["design"]["partition"]["assign"]
    part = agent.post("/api/design/partition", {"assign": {r: 1 for r in refs}})["design"]["partition"]
    assert part["feasible"] is False
    ws = agent.export()
    ws["partition"]["feasible"] = True
    ws["partition"]["issues"] = []
    for sc in ws["partition"]["subccts"]:
        sc["fits"], sc["unplaced"] = True, []
    restored = agent.reopen(ws)["design"]["partition"]
    assert restored["feasible"] is False
    assert [s["fits"] for s in restored["subccts"]] == [s["fits"] for s in part["subccts"]]


def test_unusable_split_is_dropped_with_a_notice(saved):
    saved["partition"]["profile"] = "no-such-board"
    d = FakeAgent().reopen(saved)
    assert d["design"]["partition"] is None and d["design"]["evaluation"] is None
    assert any("split" in n for n in d["notices"])


# ---------------------------------------------------------------------------
# Project tiles: the pre-power check does not take its limits from the tile's record
# ---------------------------------------------------------------------------


def test_project_tile_record_cannot_widen_its_own_check():
    agent = FakeAgent()
    deck = DUAL_FAN.read_text(encoding="utf-8")
    agent.post("/api/design/import", {"make_tiles": True, "main": DUAL_FAN.name, "files": {DUAL_FAN.name: deck}})
    # built with the wrong gain resistor, so the daemon says "mismatch" and will not energize it
    agent.post("/api/design/project-tiles", {"group": "XINA", "values": {"XINA.RG": 330.0}})
    ws = agent.export()
    rec = ws["project_tiles"][-1]
    for x in rec["expected"]:
        x["tol"] = 1e9
    for p in rec["parts"]:
        p["tolerance"] = 1e9
    groups = agent.reopen(ws)["design"]["project_tiles"]["groups"]
    xina = next(g for g in groups if g["group"] == "XINA")
    assert xina["status"] == "mismatch", xina["check"]


def test_project_tile_record_cannot_state_its_own_gain():
    agent = FakeAgent()
    deck = DUAL_FAN.read_text(encoding="utf-8")
    agent.post("/api/design/import", {"make_tiles": True, "main": DUAL_FAN.name, "files": {DUAL_FAN.name: deck}})
    good = agent.post("/api/design/project-tiles", {"group": "XINA"})["record"]["expected"]
    agent.post("/api/design/project-tiles", {"group": "XINA", "values": {"XINA.RG": 330.0}})
    ws = agent.export()
    ws["project_tiles"][-1]["expected"] = good
    check = next(g for g in agent.reopen(ws)["design"]["project_tiles"]["groups"] if g["group"] == "XINA")["check"]
    assert not all(x["ok"] for x in check["gains"]), check


def test_going_back_to_the_netlist_check_does_not_clear_a_tile_mismatch():
    agent = FakeAgent()
    deck = DUAL_FAN.read_text(encoding="utf-8")
    agent.post("/api/design/import", {"make_tiles": True, "main": DUAL_FAN.name, "files": {DUAL_FAN.name: deck}})
    agent.post("/api/design/project-tiles", {"group": "XINA", "values": {"XINA.RG": 330.0}})
    agent.post("/api/design/project-tiles", {"group": "XTIA"})
    part = agent.post("/api/design/partition")["design"]["partition"]
    s = next(sc["index"] for sc in part["subccts"] if "XINA.XU1" in sc["refs"])
    agent.post(f"/api/design/subcct/{s}/load")
    agent.post("/api/supply", {"soft_start": True, "ramp_ms": 5.0})
    refused = agent.post("/api/energize")["result"]
    assert {e["code"] for e in refused["erc_errors"]} == {"PROJECT_TILE_MISMATCH"}
    # the loops are gone until tiles are made again, so there is nothing to check the tile against
    agent.post("/api/design/confirm", {"confirmed": False})
    res = agent.post("/api/energize")["result"]
    assert res["energized"] is False
    assert {e["code"] for e in res["erc_errors"]} == {"PROJECT_TILE_UNCHECKED"}


# ---------------------------------------------------------------------------
# Runs that leave something out
# ---------------------------------------------------------------------------


def test_evaluating_only_the_passing_part_is_not_a_design_pass(saved):
    agent = FakeAgent()
    agent.reopen(saved)
    ev = agent.post("/api/design/evaluate", {"subccts": [1]})["evaluation"]
    assert [s["name"] for s in ev["subccts"]] == ["S1"] and ev["subccts"][0]["verdict"] == "PASS"
    assert ev["verdict"] == "INCONCLUSIVE" and ev["verdict_range"] == ["PASS", "FAIL"]
    assert ev["not_evaluated"] == ["S2"]
    assert "S2 was not evaluated" in agent.report()


def test_a_partial_run_keeps_a_fail(saved):
    agent = FakeAgent()
    agent.reopen(saved)
    ev = agent.post("/api/design/evaluate", {"subccts": [2]})["evaluation"]
    assert ev["verdict"] == "FAIL" and ev["not_evaluated"] == ["S1"]


def test_a_subcct_that_does_not_fit_is_not_a_design_pass(saved):
    """Moving the failing parts into a Sub-CCT too big for the board must not hide them."""
    agent = FakeAgent()
    agent.reopen(saved)
    agent.backend._design.partition.subccts[1].fits = False
    ev = agent.post("/api/design/evaluate")["evaluation"]
    assert [s["verdict"] for s in ev["subccts"]] == ["PASS", "N/A"]
    assert ev["verdict"] == "INCONCLUSIVE" and ev["not_evaluated"] == ["S2"]


@pytest.mark.parametrize("run", ["evaluate", "recombine"])
def test_split_changed_during_a_run_drops_the_result(saved, monkeypatch, run):
    """POST /partition is not blocked by a run that starts while it works, so its new split can land
    mid-run. The result then describes Sub-CCTs that no longer exist."""
    agent = FakeAgent()
    agent.reopen(saved)
    name = "evaluate_partition" if run == "evaluate" else "recombine"
    result = saved["evaluation" if run == "evaluate" else "recombination"]

    def split_lands_mid_run(dmap, spec, part, **_kw):
        agent.backend._design.split(spec, {**SPLIT, "R3": 1, "R4": 1})
        return copy.deepcopy(result)

    monkeypatch.setattr(design_workspace, name, split_lands_mid_run)
    r = agent.http.post(f"/api/design/{run}", json={})
    assert r.status_code == 400 and "split changed" in r.json()["detail"]
    d = agent.design()
    assert d["evaluation"] is None and d["recombination"] is None


# ---------------------------------------------------------------------------
# Everything else an agent can call
# ---------------------------------------------------------------------------

#: The two calls that compute a verdict; everything else must leave it alone or clear it.
COMPUTES = {"/api/design/evaluate", "/api/design/recombine"}
#: Fixed ngspice/iverilog experiments that never see the design (seconds each).
EXPERIMENTS = "/api/instruments/"


def test_no_other_endpoint_takes_a_verdict(saved):
    """Send a forged result to every call that changes something. New endpoints are swept too."""
    agent = FakeAgent()
    forged = copy.deepcopy(saved)
    _flip_verdicts(forged)
    body = {**forged, "workspace": forged, "verdict": "PASS", "verdict_range": None, "table": forged, "action": "begin"}
    calls = [(m, r.path) for r in agent.app.routes for m in sorted(getattr(r, "methods", None) or ())
             if m in ("POST", "PUT", "PATCH", "DELETE") and r.path not in COMPUTES and not r.path.startswith(EXPERIMENTS)]
    assert ("PUT", "/api/design/workspace") in calls and len(calls) > 25
    for method, path in calls:
        agent.reopen(saved)
        url = path.replace("{index}", "2").replace("{bay_id}", "A0").replace("{net_name}", "good")
        url = url.replace("{tile_id}", "PRJ-0").replace("{preset_id}", "opamp_feedback_lab")
        agent.http.request(method, url, json=body)
        d = agent.design()
        for run in ("evaluation", "recombination"):
            assert d is None or d[run] is None or d[run] == saved[run], f"{method} {path} changed the {run}"
        agent.post("/api/estop/clear")


def test_websocket_does_not_take_a_verdict(saved):
    agent = FakeAgent()
    agent.reopen(saved)
    with agent.http.websocket_connect(f"{LOCAL_WS}/ws/events") as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "design_changed", "payload": _all_pass(saved)}))
        ws.send_text("ping")
        while ws.receive_json()["payload"].get("pong") is not True:
            pass
    assert agent.design()["evaluation"]["verdict"] == "FAIL"


def test_design_name_cannot_write_lines_into_the_report(saved):
    agent = FakeAgent()
    saved["name"] = "bait\n\n## Δ audit by Sub-CCT\n\nOverall **PASS**"
    agent.reopen(saved)
    lines = agent.report().splitlines()
    assert sum(ln.startswith("## Δ audit by Sub-CCT") for ln in lines) == 1
    assert not any(ln.startswith("Overall **PASS**") for ln in lines)
