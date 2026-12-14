"""Daemon safety invariants from the 2026-12 Studio audit (docs/audit/2026-12/README.md).

X-01  the E-STOP latch is cleared only by clear_estop (SAFE-01 / BE-01 / RT-01)
X-02  E-STOP needs no lock and no client I/O; long place work runs off the event loop (SAFE-02 / BE-02 / RT-03)
X-12  preset load and Clear board refuse while energized (SAFE-03 / RT-02)
X-15  design edits refused while Evaluate / Recombine read the design (BE-03 / RT-12); design_changed push (RT-11)
X-17  every 500 is logged with a request ID and lands in the event console (BE-11)
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.backend.app import create_app  # noqa: E402
from studio.backend.schemas import BoardStateSnapshot  # noqa: E402
from studio.backend.security import SecurityConfig  # noqa: E402
from studio.backend.simulated import SimulatedBackend  # noqa: E402
from studio.backend.ws_hub import WebSocketHub  # noqa: E402
from virtual_bench.bench_api import InterlockError  # noqa: E402

LOCAL_BASE = "http://127.0.0.1:8000"
LOCAL_WS = "ws://127.0.0.1:8000"
TWO_STAGE = REPO_ROOT / "virtual-bench" / "tests" / "fixtures" / "two_stage_buck.cir"
ENERGIZABLE_PRESET = "i2c_multi_sensor"


def _client(**kw) -> tuple[TestClient, SimulatedBackend]:
    be = SimulatedBackend(load_default_preset=False, board_profile="tessera-24")
    app = create_app(be, serve_static=False,
                     security=SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token=""))
    return TestClient(app, base_url=LOCAL_BASE, **kw), be


def _energize(client: TestClient) -> None:
    assert client.post(f"/api/presets/{ENERGIZABLE_PRESET}").status_code == 200
    res = client.post("/api/energize").json()
    assert res["result"]["energized"] is True, res["result"].get("erc_errors")


def _estop(client: TestClient) -> None:
    st = client.post("/api/estop", json={"reason": "test"}).json()["state"]
    assert st["estop_latched"] is True and st["power_enabled"] is False


def _assert_still_latched(client: TestClient) -> None:
    st = client.get("/api/state").json()
    assert st["estop_latched"] is True and st["estop_reason"] == "test"
    en = client.post("/api/energize").json()
    assert en["result"]["energized"] is False and en["result"].get("blocked_by_estop") is True
    assert client.get("/api/state").json()["power_enabled"] is False


def _import_two_stage(client: TestClient) -> None:
    r = client.post("/api/design/import", json={"make_tiles": True, "main": "two_stage_buck.cir",
                                                "files": {"two_stage_buck.cir": TWO_STAGE.read_text(encoding="utf-8")}})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# X-01: only clear_estop clears the latch
# ---------------------------------------------------------------------------

def test_latch_survives_preset_load_and_clear_board():
    client, _ = _client()
    _energize(client)
    _estop(client)
    assert client.post(f"/api/presets/{ENERGIZABLE_PRESET}").status_code == 200
    _assert_still_latched(client)
    assert client.post("/api/reset").status_code == 200
    _assert_still_latched(client)
    # edits stay allowed while latched (audit decision D1, option a) and keep the latch
    assert client.post(f"/api/presets/{ENERGIZABLE_PRESET}").status_code == 200
    _assert_still_latched(client)
    # the explicit reset is the one way out
    assert client.post("/api/estop/clear").json()["state"]["estop_latched"] is False
    assert client.post("/api/energize").json()["result"]["energized"] is True


def test_latch_survives_place_design_and_load_subcct():
    client, _ = _client()
    _estop(client)
    _import_two_stage(client)
    assert client.post("/api/design/place", json={"apply": True}).status_code == 200
    _assert_still_latched(client)
    part = client.post("/api/design/partition", json={}).json()["design"]["partition"]
    assert client.post(f"/api/design/subcct/{part['subccts'][0]['index']}/load").status_code == 200
    _assert_still_latched(client)
    # undo puts the board back but never touches the latch either
    assert client.post("/api/history/undo").status_code == 200
    _assert_still_latched(client)


# ---------------------------------------------------------------------------
# X-12: preset / Clear board refuse while energized
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("call", [
    lambda c: c.post(f"/api/presets/{ENERGIZABLE_PRESET}"),
    lambda c: c.post("/api/presets/erc_fault_demo"),
    lambda c: c.post("/api/reset"),
])
def test_preset_and_reset_refused_while_energized(call):
    client, _ = _client()
    _energize(client)
    before = client.get("/api/state").json()
    r = call(client)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "INTERLOCK_ENERGIZED"
    after = client.get("/api/state").json()
    assert after["power_enabled"] is True
    assert after["seated_tiles"] == before["seated_tiles"] and after["nets"] == before["nets"]


# ---------------------------------------------------------------------------
# X-02: E-STOP is independent of the board lock and of slow clients
# ---------------------------------------------------------------------------

def test_estop_does_not_wait_for_the_state_lock():
    async def run():
        be = SimulatedBackend(load_default_preset=False, board_profile="tessera-24")
        be._apply_preset_sync(ENERGIZABLE_PRESET)
        await be.energize()
        assert be._bench.power_enabled
        await be._broadcast_snapshot()
        async with be._state_lock:  # a long edit holds the lock
            out = await asyncio.wait_for(be.estop(reason="held"), timeout=1.0)
            assert be._bench.power_enabled is False and be._estop_latched is True
            # the response is still a full snapshot, with current safety fields
            st = BoardStateSnapshot(**out["state"])
            assert st.power_enabled is False and st.estop_latched is True and st.estop_reason == "held"

    asyncio.run(run())


def test_energize_stays_off_if_estop_arrives_during_its_checks():
    async def run():
        be = SimulatedBackend(load_default_preset=False, board_profile="tessera-24")
        be._apply_preset_sync(ENERGIZABLE_PRESET)

        def gate_with_estop():  # the project tile check runs in a thread, without blocking E-STOP
            be._bench.estop(reason="mid")
            be._estop_latched, be._estop_reason = True, "mid"
            return []

        be._project_tile_gate_sync = gate_with_estop  # type: ignore[method-assign]
        with pytest.raises(InterlockError):
            await be.energize()
        assert be._bench.power_enabled is False

    asyncio.run(run())


def test_estop_answers_while_a_slow_place_runs():
    """Place/route run in a worker thread now: health and E-STOP answer during a long place (RT-03)."""
    client, be = _client()
    _import_two_stage(client)
    ws = be._design
    real_place = ws.place
    started = threading.Event()

    def slow_place(*a, **kw):
        started.set()
        time.sleep(2.0)
        return real_place(*a, **kw)

    ws.place = slow_place  # type: ignore[method-assign]
    out: dict = {}
    th = threading.Thread(target=lambda: out.update(res=client.post("/api/design/place", json={"apply": True})))
    th.start()
    assert started.wait(5)
    t0 = time.perf_counter()
    assert client.get("/api/health").status_code == 200
    es = client.post("/api/estop", json={"reason": "test"})
    dt = time.perf_counter() - t0
    assert es.status_code == 200 and es.json()["state"]["estop_latched"] is True
    assert dt < 1.0, f"E-STOP took {dt:.2f} s while a place was running"
    th.join(10)
    assert out["res"].status_code == 200
    _assert_still_latched(client)


class _StuckSocket:
    def __init__(self):
        self.sent = []
        self.closed = False

    async def send_json(self, msg):
        await asyncio.sleep(3600)

    async def close(self, code=1000):
        self.closed = True


class _GoodSocket(_StuckSocket):
    async def send_json(self, msg):
        self.sent.append(msg)


def test_ws_broadcast_drops_a_stuck_client_within_the_timeout():
    async def run():
        hub = WebSocketHub(send_timeout_s=0.2)
        stuck, good = _StuckSocket(), _GoodSocket()
        hub._connections |= {stuck, good}
        t0 = time.perf_counter()
        await hub.broadcast("event", {"x": 1})
        assert time.perf_counter() - t0 < 1.0
        assert good.sent == [{"type": "event", "payload": {"x": 1}}]
        assert hub.client_count == 1
        await asyncio.sleep(0.05)
        assert stuck.closed

    asyncio.run(run())


def test_estop_over_websocket():
    client, _ = _client()
    _energize(client)
    with client.websocket_connect(f"{LOCAL_WS}/ws/events") as ws:
        assert ws.receive_json()["type"] == "state_snapshot"
        ws.send_text('{"type": "estop", "reason": "test"}')
        for _ in range(20):
            msg = ws.receive_json()
            if msg["type"] == "state_snapshot" and msg["payload"]["estop_latched"]:
                break
        else:
            pytest.fail("no latched snapshot after a WS E-STOP")
    _assert_still_latched(client)


# ---------------------------------------------------------------------------
# X-15: design edits during Evaluate; design_changed push
# ---------------------------------------------------------------------------

def test_design_edits_refused_while_evaluate_runs():
    client, be = _client()
    _import_two_stage(client)
    assert client.post("/api/design/partition", json={}).status_code == 200
    ws = be._design
    real_eval = ws.evaluate
    started, release = threading.Event(), threading.Event()

    def held_eval(*a, **kw):
        started.set()
        release.wait(20)
        return real_eval(*a, **kw)

    ws.evaluate = held_eval  # type: ignore[method-assign]
    out: dict = {}
    th = threading.Thread(target=lambda: out.update(
        res=client.post("/api/design/evaluate", json={"analyses": [".tran 1u 1m"]})))
    th.start()
    try:
        assert started.wait(10)
        deck = TWO_STAGE.read_text(encoding="utf-8")
        refused = {
            "partition": client.post("/api/design/partition", json={}),
            "settings": client.post("/api/design/settings", json={"rail_voltages": {"vin": 12.0}}),
            "import": client.post("/api/design/import", json={"make_tiles": True, "main": "b.cir", "files": {"b.cir": deck}}),
            "place": client.post("/api/design/place", json={}),
            "confirm": client.post("/api/design/confirm", json={"confirmed": False}),
            "tiles": client.post("/api/design/tiles"),
            "close": client.delete("/api/design"),
            "load": client.post("/api/design/subcct/1/load"),
        }
        for name, r in refused.items():
            assert r.status_code == 409, (name, r.text)
            assert r.json()["error"]["code"] == "SIM_BUSY", name
            assert "reading this design" in r.json()["detail"], name
    finally:
        release.set()
        th.join(60)
    assert out["res"].status_code == 200, out["res"].text
    # free again afterwards
    assert client.post("/api/design/partition", json={}).status_code == 200


def test_design_changed_is_pushed_to_every_client():
    client, _ = _client()
    with client.websocket_connect(f"{LOCAL_WS}/ws/events") as a, client.websocket_connect(f"{LOCAL_WS}/ws/events") as b:
        a.receive_json(), b.receive_json()
        _import_two_stage(client)
        for ws in (a, b):
            for _ in range(20):
                msg = ws.receive_json()
                if msg["type"] == "design_changed":
                    assert msg["payload"]["design"] == "two_stage_buck" and msg["payload"]["rev"] >= 1
                    break
            else:
                pytest.fail("no design_changed message")


# ---------------------------------------------------------------------------
# X-17: 500s are logged and shown
# ---------------------------------------------------------------------------

def test_unhandled_error_is_logged_with_request_id(caplog):
    client, be = _client(raise_server_exceptions=False)

    async def broken(*_a, **_kw):
        raise KeyError("boom")

    be.get_state = broken  # type: ignore[method-assign]   # unwrapped route -> generic handler
    be.run_erc = broken  # type: ignore[method-assign]     # wrapped route -> INTERNAL StudioHTTPError
    with caplog.at_level(logging.INFO, logger="tessera.studio"):
        for path, method in (("/api/state", "get"), ("/api/erc", "post")):
            r = getattr(client, method)(path, headers={"X-Request-ID": "req-abc123"})
            assert r.status_code == 500
            assert r.headers["x-request-id"] == "req-abc123"
            assert r.json()["error"]["code"] == "INTERNAL"
            assert r.json()["error"]["request_id"] == "req-abc123"
    errors = [rec for rec in caplog.records if rec.levelno >= logging.ERROR and rec.name.startswith("tessera.studio")]
    assert any(rec.exc_info and "boom" in str(rec.exc_info[1]) for rec in errors)
    events = client.get("/api/events").json()["events"]
    daemon_errors = [e for e in events if e["severity"] == "ERROR" and e["source"] == "daemon"]
    assert len(daemon_errors) == 2 and "req-abc123" in daemon_errors[-1]["message"]


def test_requests_get_an_id_and_events_reach_the_log(caplog):
    client, _ = _client()
    with caplog.at_level(logging.DEBUG, logger="tessera.studio"):
        r = client.get("/api/health")
        assert len(r.headers["x-request-id"]) >= 8
        _estop(client)
    assert any(rec.name == "tessera.studio.events" and rec.levelno == logging.CRITICAL for rec in caplog.records)
    assert any(rec.name == "tessera.studio.api" and "/api/estop" in rec.getMessage() for rec in caplog.records)


def test_shutdown_powers_down():
    be = SimulatedBackend(load_default_preset=False, board_profile="tessera-24")
    app = create_app(be, serve_static=False,
                     security=SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token=""))
    with TestClient(app, base_url=LOCAL_BASE) as client:
        _energize(client)
        assert be._bench.power_enabled
    assert be._bench.power_enabled is False
