"""Undo / redo of Studio edits (studio/backend/history.py)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.backend.app import create_app
from studio.backend.history import History
from studio.backend.security import SecurityConfig
from studio.backend.simulated import SimulatedBackend

DUAL_FAN_DECK = REPO_ROOT / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"
TWO_STAGE = REPO_ROOT / "virtual-bench" / "tests" / "fixtures" / "two_stage_buck.cir"


@pytest.fixture(params=("tessera-24", "rev1"))
def client(request) -> TestClient:
    app = create_app(
        SimulatedBackend(load_default_preset=False, board_profile=request.param),
        serve_static=False,
        security=SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token=""),
    )
    return TestClient(app, base_url="http://127.0.0.1:8000")


def _board(st: dict) -> dict:
    """The parts of a snapshot an undo must put back exactly."""
    keys = ("board_profile", "seated_tiles", "pin_labels", "bay_rails", "bay_ocp_limits", "nets", "supply",
            "active_preset", "active_design")
    out = {k: st[k] for k in keys}
    out["routes"] = st["routing"]["allocations"] if st["routing"] else None
    return out


def _hist(c: TestClient) -> dict:
    return c.get("/api/history").json()


def _undo(c: TestClient, status: int = 200) -> dict:
    r = c.post("/api/history/undo")
    assert r.status_code == status, r.text
    return r.json()


def _redo(c: TestClient, status: int = 200) -> dict:
    r = c.post("/api/history/redo")
    assert r.status_code == status, r.text
    return r.json()


def test_empty_history_says_nothing_to_undo(client):
    h = _hist(client)
    assert h["can_undo"] is False and h["can_redo"] is False and h["undo"] == []
    assert "not undoable" in h["not_undoable"]
    assert client.get("/api/state").json()["history"]["can_undo"] is False
    assert "Nothing to undo" in _undo(client, 400)["detail"]
    assert "Nothing to redo" in _redo(client, 400)["detail"]


def test_board_edits_undo_and_redo_one_step_at_a_time(client):
    s0 = _board(client.get("/api/state").json())
    steps = [
        lambda: client.post("/api/tiles", json={"bay_id": "A0", "part_id": "OPA172_OPAMP"}),
        lambda: client.post("/api/tiles", json={"bay_id": "A1", "part_id": "PASSIVE_RC_PAIR"}),
        lambda: client.post("/api/rails", json={"bay_id": "A0", "rail_name": "VPOS", "voltage_v": 12.0}),
        lambda: client.post("/api/nets", json={"name": "AMP_SUM", "endpoints": [["A0", 2], ["A1", 2]],
                                              "max_voltage_v": 5.0}),
        lambda: client.put("/api/tiles/A0/pin-labels", json={"labels": {"6": "Vout"}}),
        lambda: client.post("/api/supply", json={"soft_start": True, "ramp_ms": 3.0}),
        lambda: client.delete("/api/rails/A0"),
        lambda: client.delete("/api/nets/AMP_SUM"),
        lambda: client.delete("/api/tiles/A1"),
    ]
    states = [s0]
    for step in steps:
        r = step()
        assert r.status_code == 200, r.text
        states.append(_board(client.get("/api/state").json()))

    h = _hist(client)
    assert h["undo_count"] == len(steps)
    assert h["undo"][0]["label"] == "Remove PASSIVE_RC_PAIR from A1"
    assert [e["label"] for e in h["undo"][-3:]] == ["Set A0.VPOS to 12 V", "Place PASSIVE_RC_PAIR in A1", "Place OPA172_OPAMP in A0"]

    for i in range(len(steps), 0, -1):
        body = _undo(client)
        assert _board(body["state"]) == states[i - 1], f"undo back to step {i - 1}"
        assert body["state"]["history"]["redo_count"] == len(steps) - i + 1
    assert _hist(client)["can_undo"] is False
    for i in range(1, len(steps) + 1):
        body = _redo(client)
        assert _board(body["state"]) == states[i], f"redo to step {i}"
    assert _hist(client)["can_redo"] is False

    # undo/redo shows in the event log
    msgs = [e["message"] for e in client.get("/api/events").json()["events"]]
    assert any(m.startswith("Undid: ") for m in msgs) and any(m.startswith("Redid: ") for m in msgs)


def test_a_new_edit_clears_redo_and_failed_edits_record_nothing(client):
    client.post("/api/tiles", json={"bay_id": "D0", "part_id": "RP2040_XIAO"})
    client.post("/api/tiles", json={"bay_id": "D1", "part_id": "BME280_I2C"})
    _undo(client)
    assert _hist(client)["can_redo"] is True
    client.post("/api/tiles", json={"bay_id": "D1", "part_id": "SHT40_I2C"})
    h = _hist(client)
    assert h["can_redo"] is False and h["undo_count"] == 2

    # refused edits and no-ops are not history steps
    assert client.post("/api/tiles", json={"bay_id": "D0", "part_id": "NOPE"}).status_code == 400
    assert client.delete("/api/nets/NOT_THERE").status_code == 200
    assert client.delete("/api/tiles/D2").status_code == 200  # empty bay
    assert _hist(client)["undo_count"] == 2


def test_clear_board_and_preset_are_undoable(client):
    assert client.post("/api/presets/opamp_feedback_lab").status_code == 200
    lab = _board(client.get("/api/state").json())
    assert client.post("/api/reset").status_code == 200
    assert client.get("/api/state").json()["seated_tiles"] == {}
    assert _hist(client)["undo"][0]["label"] == "Clear the board"
    assert _board(_undo(client)["state"]) == lab
    body = _undo(client)
    assert body["undone"].startswith("Load preset") and body["state"]["seated_tiles"] == {}
    assert body["state"]["active_preset"] is None


def test_board_profile_switch_is_undoable(client):
    start = client.get("/api/state").json()["board_profile"]
    other = "rev1" if start == "tessera-24" else "tessera-24"
    client.post("/api/tiles", json={"bay_id": "A0", "part_id": "OPA172_OPAMP"})
    before = _board(client.get("/api/state").json())
    assert client.post("/api/board-profile", json={"profile_id": other}).status_code == 200
    assert client.get("/api/state").json()["board_profile"] == other
    assert _board(_undo(client)["state"]) == before
    assert client.get("/api/catalog").json()["board_spec"]["profile_id"] == start
    assert _redo(client)["state"]["board_profile"] == other


def test_energized_bench_blocks_board_undo_but_not_pin_renames(client):
    assert client.post("/api/presets/opamp_feedback_lab").status_code == 200
    assert client.put("/api/tiles/A0/pin-labels", json={"labels": {"3": "Vin"}}).status_code == 200
    assert client.post("/api/energize").json()["result"]["energized"] is True
    # energize is not a history step
    assert _hist(client)["undo"][0]["label"] == "Rename pins on A0"

    # a rename can be undone live, like the rename itself
    body = _undo(client)
    assert body["undone"] == "Rename pins on A0" and body["state"]["pin_labels"] == {}
    assert body["state"]["power_enabled"] is True
    h = body["state"]["history"]
    assert "energized" in h["undo_blocked"] and h["redo_blocked"] is None

    # the preset load under it needs the bench off: refused with a clear reason, nothing changes
    r = client.post("/api/history/undo")
    assert r.status_code == 409
    assert "energized" in r.json()["detail"] and "De-energize" in r.json()["detail"]
    st = client.get("/api/state").json()
    assert st["power_enabled"] is True and st["seated_tiles"]

    assert client.post("/api/de-energize").status_code == 200
    assert client.get("/api/state").json()["history"]["undo_blocked"] is None
    assert _undo(client)["state"]["seated_tiles"] == {}


def test_estop_state_survives_undo(client):
    client.post("/api/tiles", json={"bay_id": "D0", "part_id": "RP2040_XIAO"})
    client.post("/api/estop", json={"reason": "test"})
    st = _undo(client)["state"]
    assert st["estop_latched"] is True and st["seated_tiles"] == {}


def test_project_open_is_one_undo_step(client):
    client.post("/api/tiles", json={"bay_id": "D0", "part_id": "RP2040_XIAO"})
    before = _board(client.get("/api/state").json())
    assert client.post("/api/history/group", json={"action": "begin", "label": "Open project lab"}).status_code == 200
    assert client.get("/api/state").json()["history"]["grouping"] == "Open project lab"
    client.post("/api/reset")
    client.post("/api/tiles", json={"bay_id": "A0", "part_id": "OPA172_OPAMP"})
    client.post("/api/rails", json={"bay_id": "A0", "rail_name": "VPOS", "voltage_v": 5.0})
    assert client.post("/api/history/group", json={"action": "end"}).status_code == 200
    h = _hist(client)
    assert h["undo_count"] == 2 and h["undo"][0]["label"] == "Open project lab" and h["grouping"] is None
    assert _board(_undo(client)["state"]) == before

    # an empty group records nothing; a bad action is refused
    client.post("/api/history/group", json={"action": "begin", "label": "nothing"})
    client.post("/api/history/group", json={"action": "end"})
    assert _hist(client)["undo_count"] == 1
    assert client.post("/api/history/group", json={"action": "sideways"}).status_code == 422


def test_design_edits_undo_without_touching_the_board(client):
    client.post("/api/tiles", json={"bay_id": "D0", "part_id": "RP2040_XIAO"})
    r = client.post("/api/design/import", json={"make_tiles": True, "main": "two_stage_buck.cir",
                                                "files": {"two_stage_buck.cir": TWO_STAGE.read_text(encoding="utf-8")}})
    assert r.status_code == 200, r.text
    part = client.post("/api/design/partition", json={}).json()["design"]["partition"]
    assert part["subccts"]
    h = _hist(client)
    assert [e["label"] for e in h["undo"][:2]] == ["Split two_stage_buck into Sub-CCTs", "Import design two_stage_buck"]

    # a board edit after the split; undoing the split must leave it alone
    client.post("/api/tiles", json={"bay_id": "D1", "part_id": "BME280_I2C"})
    _undo(client)  # the board edit
    board = _board(client.get("/api/state").json())
    body = _undo(client)  # the split
    assert body["undone"] == "Split two_stage_buck into Sub-CCTs"
    assert body["design"]["partition"] is None
    assert _board(body["state"]) == board
    body = _undo(client)  # the import
    assert body["design"] is None and client.get("/api/design").json() == {"design": None}
    assert _board(body["state"]) == board

    body = _redo(client)
    assert body["design"]["name"] == "two_stage_buck" and body["design"]["partition"] is None
    body = _redo(client)
    assert body["design"]["partition"]["subccts"] == part["subccts"]


def test_subcct_load_undo_restores_board_and_design(client):
    r = client.post("/api/design/import", json={"make_tiles": True, "main": "two_stage_buck.cir",
                                                "files": {"two_stage_buck.cir": TWO_STAGE.read_text(encoding="utf-8")}})
    assert r.status_code == 200
    client.post("/api/design/partition", json={})
    empty = _board(client.get("/api/state").json())
    assert client.post("/api/design/subcct/1/load").status_code == 200
    assert client.get("/api/state").json()["active_design"] == "two_stage_buck · S1"
    body = _undo(client)
    assert body["undone"] == "Load S1 of two_stage_buck on the board"
    assert _board(body["state"]) == empty and body["design"]["partition"] is not None


def test_close_design_and_project_tiles_are_undoable(client):
    r = client.post(
        "/api/design/import",
        json={"make_tiles": True, "main": "dual_fan_demo.cir", "files": {"dual_fan_demo.cir": DUAL_FAN_DECK.read_text(encoding="utf-8")}},
    )
    assert r.status_code == 200
    rec = client.post("/api/design/project-tiles", json={"group": "XINA"}).json()["record"]
    assert client.get("/api/catalog").json()["tiles"] and any(
        t["part_id"] == rec["id"] for t in client.get("/api/catalog").json()["tiles"]
    )
    assert client.delete("/api/design").status_code == 200
    body = _undo(client)
    assert body["undone"] == "Close design dual_fan_demo"
    assert [r["id"] for r in body["design"]["project_tiles"]["records"]] == [rec["id"]]
    assert any(t["part_id"] == rec["id"] for t in client.get("/api/catalog").json()["tiles"])

    body = _undo(client)
    assert body["undone"] == "Register project tile for XINA"
    assert body["design"]["project_tiles"]["records"] == []
    assert not any(t["part_id"] == rec["id"] for t in client.get("/api/catalog").json()["tiles"])


def test_history_is_capped():
    h = History(limit=3)
    for i in range(5):
        h.push(f"edit {i}", frozenset({"board"}), {})
    assert [e.label for e in h.undo_stack] == ["edit 2", "edit 3", "edit 4"]
