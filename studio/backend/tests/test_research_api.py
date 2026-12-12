"""Daemon API for the research lessons: path stacking, sticky routing, per-board calibration,
force/sense ERC findings, and undo of each new state-changing endpoint."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.backend.app import create_app
from studio.backend.security import SecurityConfig
from studio.backend.simulated import SimulatedBackend

PROFILES = ("rev1", "tessera-24", "tessera-24-modular", "tessera-24-a4")


def _client(profile: str, cal_dir: Path) -> TestClient:
    app = create_app(
        SimulatedBackend(load_default_preset=False, board_profile=profile, calibration_dir=cal_dir),
        serve_static=False,
        security=SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token=""),
    )
    return TestClient(app, base_url="http://127.0.0.1:8000")


@pytest.fixture(params=PROFILES)
def client(request, tmp_path) -> TestClient:
    c = _client(request.param, tmp_path / "cal")
    c.profile = request.param  # type: ignore[attr-defined]
    return c


def _analog_bays(c: TestClient, n: int = 2):
    cat = c.get("/api/catalog").json()
    board = next(v for v in cat.values() if isinstance(v, dict) and "zone_bays" in v)
    return board["zone_bays"]["ANALOG"][:n]


def _divider(c: TestClient) -> dict:
    """DMM/SMU feeding two PT-S4 legs over the matrix (the PR 80 shape)."""
    bays = _analog_bays(c)
    for b in bays:
        assert c.post("/api/tiles", json={"bay_id": b, "part_id": "PT_S4"}).status_code == 200
    r = c.post("/api/nets", json={"name": "V3V3", "endpoints": [["DMM_SMU", "OUT"]] + [[b, 7] for b in bays],
                                  "max_voltage_v": 3.3})
    assert r.status_code == 200, r.text
    return r.json()["state"]


def _alloc(state: dict, name: str) -> dict:
    return next(a for a in state["routing"]["allocations"] if a["net_name"] == name)


def _undo(c: TestClient) -> dict:
    r = c.post("/api/history/undo")
    assert r.status_code == 200, r.text
    return r.json()["state"]


def test_dc_feed_is_stacked_and_flagged_with_a_structured_fix(client):
    st = _divider(client)
    a = _alloc(st, "V3V3")
    assert a["paths"] == 2 and a["stack_buses"] and a["r_series_ohm"] < a["r_series_single_ohm"]
    assert st["stack_policy"]["preset"] == "dc"
    assert st["calibration"]["source"] == "datasheet"
    (w,) = [w for w in st["erc"]["warnings"] if w["code"] == "FORCE_SENSE_SHARED"]
    assert w["net_name"] == "V3V3" and w["hint"] and w["fix"]["kind"] == "force_sense"
    assert w["fix"]["options"][0]["id"] == "rail_pad"
    assert st["erc"]["passed"] is True  # a warning, not a blocker


def test_net_stack_override_and_its_undo(client):
    _divider(client)
    r = client.put("/api/nets/V3V3/stack", json={"paths": 3})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"]["paths_routed"] == 3
    st = body["state"]
    assert _alloc(st, "V3V3")["paths"] == 3
    assert next(n for n in st["nets"] if n["name"] == "V3V3")["stack"] == 3
    assert st["history"]["undo"][0]["label"] == "Route V3V3 on 3 parallel path(s)"
    st = _undo(client)
    assert _alloc(st, "V3V3")["paths"] == 2
    assert next(n for n in st["nets"] if n["name"] == "V3V3")["stack"] is None
    # editing the net keeps its override
    client.put("/api/nets/V3V3/stack", json={"paths": 1})
    net = next(n for n in client.get("/api/state").json()["nets"] if n["name"] == "V3V3")
    r = client.post("/api/nets", json={**{k: net[k] for k in ("name", "endpoints", "max_voltage_v")}, "est_current_ma": 2.0})
    assert next(n for n in r.json()["state"]["nets"] if n["name"] == "V3V3")["stack"] == 1
    bad = client.put("/api/nets/NOPE/stack", json={"paths": 2})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "UNKNOWN_NET"


def test_stacking_policy_endpoint_and_undo(client):
    _divider(client)
    r = client.put("/api/routing/stacking", json={"preset": "off"})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["stack_policy"]["preset"] == "off" and _alloc(st, "V3V3")["paths"] == 1
    st = _undo(client)
    assert st["stack_policy"]["preset"] == "dc" and _alloc(st, "V3V3")["paths"] == 2
    bad = client.put("/api/routing/stacking", json={"preset": "turbo"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "STACKING_INVALID"


def test_routes_are_sticky_unless_fresh(client):
    _divider(client)
    lanes = _alloc(client.get("/api/state").json(), "V3V3")["buses_allocated"]
    st = client.post("/api/route").json()["state"]
    assert _alloc(st, "V3V3")["buses_allocated"] == lanes and st["routing"]["moved_nets"] == []
    assert client.post("/api/route?fresh=true").status_code == 200


def test_calibration_load_undo_and_store(client, tmp_path):
    _divider(client)
    got = client.get("/api/calibration").json()
    assert got["calibration"]["source"] == "datasheet"
    path = Path(got["path"])
    assert not path.exists()
    single = _alloc(client.get("/api/state").json(), "V3V3")["r_series_single_ohm"]
    table = {"profile_id": client.profile, "board_serial": "SN-1", "switch_r_on": {"CH446Q_PASS": 90.0}}
    r = client.put("/api/calibration", json={"table": table})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["calibration"]["source"] == "measured" and st["calibration"]["board_serial"] == "SN-1"
    assert _alloc(st, "V3V3")["r_series_single_ohm"] > single + 40
    assert json.loads(path.read_text())["board_serial"] == "SN-1"
    assert st["history"]["undo"][0]["label"] == "Load calibration for board SN-1"
    # undo puts the datasheet values back, in the store too
    st = _undo(client)
    assert st["calibration"]["source"] == "datasheet" and not path.exists()
    assert _alloc(st, "V3V3")["r_series_single_ohm"] == pytest.approx(single)
    # a reset of the board keeps the calibration
    client.put("/api/calibration", json={"table": table})
    client.post("/api/reset")
    assert client.get("/api/state").json()["calibration"]["board_serial"] == "SN-1"
    assert client.delete("/api/calibration").json()["calibration"]["source"] == "datasheet"


def test_calibration_for_another_board_is_refused(client):
    other = "rev1" if client.profile != "rev1" else "tessera-24"
    r = client.put("/api/calibration", json={"table": {"profile_id": other, "switch_r_on": {"CH446Q_PASS": 60}}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "CALIBRATION_WRONG_BOARD"
    r = client.put("/api/calibration", json={"table": {"profile_id": client.profile, "lane_r_on": {"NOPE": 60}}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "CALIBRATION_INVALID"


def test_calibration_and_stacking_are_locked_while_energized(tmp_path):
    c = _client("rev1", tmp_path / "cal")
    c.post("/api/presets/opamp_feedback_lab")
    assert c.post("/api/energize").json()["result"]["energized"] is True
    table = {"profile_id": "rev1", "switch_r_on": {"CH446Q_PASS": 70}}
    for r in (c.put("/api/calibration", json={"table": table}),
              c.put("/api/routing/stacking", json={"preset": "all"})):
        assert r.status_code == 409 and r.json()["error"]["code"] == "INTERLOCK_ENERGIZED"


def test_calibration_survives_a_restart_and_follows_the_profile(tmp_path):
    c = _client("tessera-24", tmp_path / "cal")
    table = {"profile_id": "tessera-24", "board_serial": "T24-9", "switch_r_on": {"CH446Q_PASS": 61.0}}
    assert c.put("/api/calibration", json={"table": table}).status_code == 200
    c2 = _client("tessera-24", tmp_path / "cal")
    assert c2.get("/api/state").json()["calibration"]["board_serial"] == "T24-9"
    st = c2.post("/api/board-profile", json={"profile_id": "rev1"}).json()["state"]
    assert st["calibration"]["source"] == "datasheet"
    st = _undo(c2)
    assert st["board_profile"] == "tessera-24" and st["calibration"]["board_serial"] == "T24-9"
