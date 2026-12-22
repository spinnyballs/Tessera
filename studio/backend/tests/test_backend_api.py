"""Integration & contract tests for the Tessera BenchBackend FastAPI + WebSocket daemon."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.backend.app import create_app
from studio.backend.security import SecurityConfig
from studio.backend.simulated import SimulatedBackend

LOCAL_BASE = "http://127.0.0.1:8000"
STUDIO_ORIGIN = "http://127.0.0.1:5173"
LOCAL_WS = "ws://127.0.0.1:8000"


PROFILES = ("tessera-24", "rev1")
_PROFILE = {"id": PROFILES[0]}


@pytest.fixture(autouse=True, params=PROFILES)
def board_profile(request):
    """Run every test on the Studio default (24-bay) and the Rev-1 proof profile."""
    _PROFILE["id"] = request.param
    yield request.param
    _PROFILE["id"] = PROFILES[0]


def _make_client(security: SecurityConfig | None = None, profile: str | None = None) -> TestClient:
    app = create_app(
        SimulatedBackend(load_default_preset=False, board_profile=profile or _PROFILE["id"]),
        serve_static=False,
        security=security or SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token=""),
    )
    return TestClient(app, base_url=LOCAL_BASE)


def test_health_and_catalog_contract(board_profile):
    client = _make_client()
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["backend_mode"] == "SIMULATED"

    cat = client.get("/api/catalog")
    assert cat.status_code == 200
    data = cat.json()
    assert data["backend_mode"] == "SIMULATED"
    bs = data["board_spec"]
    assert bs["profile_id"] == board_profile
    assert set(PROFILES) <= {p["id"] for p in bs["profiles"]}
    if board_profile == "rev1":
        assert len(bs["bays"]) == 8
        assert [len(bs["zone_bays"][z]) for z in ("DIGITAL", "ANALOG", "POWER")] == [3, 3, 2]
        assert bs["num_analog_buses"] == 12
        assert bs["total_crosspoint_switches"] == 596
        assert bs["ch446q_ic_count"] == 6
        assert bs["num_hv_abus"] == 2
        assert bs["adg1414_ic_count"] == 4
        assert len(bs["hv_abus_taps"]) == 16
    else:
        assert len(bs["bays"]) == 24
        assert bs["zone_bays"]["DIGITAL"] == [f"D{i}" for i in range(9)]
        assert bs["zone_bays"]["ANALOG"] == [f"A{i}" for i in range(9)]
        assert bs["zone_bays"]["POWER"] == [f"P{i}" for i in range(6)]
        assert bs["num_modules"] == 3
        assert {b["module"] for b in bs["bays"].values()} == {0, 1, 2}
        assert bs["num_analog_buses"] == 36
        assert bs["num_hv_abus"] == 6
        assert len(bs["scope_channels"]) == 12 and len(bs["awg_channels"]) == 6
    assert data["zone_voltage_limits"]["ANALOG"] == [-15.0, 15.0]
    assert "HV_ANALOG" in data["net_classes"]
    assert len([t for t in data["tiles"] if not t.get("project_tile")]) == 18
    assert any(p["id"] == "erc_fault_demo" for p in data["presets"])


def test_full_circuit_build_erc_block_fix_energize_and_interlocks():
    client = _make_client()

    # Build circuit from scratch via REST
    assert client.post("/api/tiles", json={"bay_id": "D0", "part_id": "RP2040_XIAO"}).status_code == 200
    assert client.post("/api/tiles", json={"bay_id": "D1", "part_id": "BME280_I2C"}).status_code == 200
    assert client.post("/api/tiles", json={"bay_id": "A0", "part_id": "OPA172_OPAMP"}).status_code == 200
    assert client.post("/api/tiles", json={"bay_id": "A1", "part_id": "PASSIVE_RC_PAIR"}).status_code == 200

    assert client.post("/api/rails", json={"bay_id": "D0", "rail_name": "VDD_DIG", "voltage_v": 3.3, "current_limit_a": 0.25}).status_code == 200
    assert client.post("/api/rails", json={"bay_id": "D0", "rail_name": "GND", "voltage_v": 0.0}).status_code == 200
    # Intentional 12V fault on 3.6V BME280
    assert client.post("/api/rails", json={"bay_id": "D1", "rail_name": "VDD_DIG", "voltage_v": 12.0}).status_code == 200
    assert client.post("/api/rails", json={"bay_id": "D1", "rail_name": "GND", "voltage_v": 0.0}).status_code == 200
    assert client.post("/api/rails", json={"bay_id": "A0", "rail_name": "VPOS", "voltage_v": 12.0}).status_code == 200
    assert client.post("/api/rails", json={"bay_id": "A0", "rail_name": "VNEG", "voltage_v": -12.0}).status_code == 200
    assert client.post("/api/rails", json={"bay_id": "A0", "rail_name": "GND", "voltage_v": 0.0}).status_code == 200

    assert client.post(
        "/api/nets",
        json={"name": "I2C_SDA", "endpoints": [["D0", 1], ["D1", 1]], "est_current_ma": 3.0, "max_voltage_v": 3.3},
    ).status_code == 200
    assert client.post(
        "/api/nets",
        json={"name": "AMP_OUT", "endpoints": [["A0", 6], ["A1", 1], ["SCOPE_CH1", "IN"]], "max_voltage_v": 10.0, "min_voltage_v": -10.0},
    ).status_code == 200

    # Energize must be BLOCKED by ERC
    en1 = client.post("/api/energize").json()
    assert en1["result"]["energized"] is False
    assert en1["state"]["power_enabled"] is False
    codes = {e["code"] for e in en1["result"]["erc_errors"]}
    assert "OVERVOLTAGE_RAIL" in codes

    # Fix D1 rail to 3.3V -> energize succeeds
    assert client.post("/api/rails", json={"bay_id": "D1", "rail_name": "VDD_DIG", "voltage_v": 3.3}).status_code == 200
    en2 = client.post("/api/energize").json()
    assert en2["result"]["energized"] is True
    assert en2["state"]["power_enabled"] is True
    assert en2["state"]["telemetry"]["D0"]["rails"]["VDD_DIG"]["current_ma"] == 45.0
    # no board is attached: every bay's numbers say so, so the UI can't show them as readings
    assert {t["source"] for t in en2["state"]["telemetry"].values()} == {"SIMULATED"}

    # Hot-switch interlock must return 409 Conflict while energized
    assert client.post("/api/tiles", json={"bay_id": "D2", "part_id": "SHT40_I2C"}).status_code == 409
    assert client.delete("/api/tiles/D1").status_code == 409
    assert client.post("/api/rails", json={"bay_id": "D1", "rail_name": "VDD_DIG", "voltage_v": 1.8}).status_code == 409
    assert client.delete("/api/rails/D1").status_code == 409
    assert client.delete("/api/nets/I2C_SDA").status_code == 409

    # Live SPICE export works even while energized
    sp = client.post("/api/spice/export", json={"include_inductance": True})
    assert sp.status_code == 200
    sp_data = sp.json()
    assert sp_data["net_count"] == 2
    assert ".subckt tessera_board_interconnect" in sp_data["spice_text"]

    # E-STOP kills power and latches safety gate
    es = client.post("/api/estop", json={"reason": "test_emergency"}).json()
    assert es["state"]["power_enabled"] is False
    assert es["state"]["estop_latched"] is True

    # Cannot re-energize while E-STOP is latched
    en_blocked = client.post("/api/energize").json()
    assert en_blocked["result"]["energized"] is False
    assert en_blocked["result"]["blocked_by_estop"] is True

    # Clear E-STOP latch -> can mutate and re-energize
    cl = client.post("/api/estop/clear").json()
    assert cl["state"]["estop_latched"] is False
    assert client.delete("/api/nets/I2C_SDA").status_code == 200
    assert client.delete("/api/rails/D1", params={"rail_name": "VDD_DIG"}).status_code == 200
    assert client.delete("/api/tiles/D1").status_code == 200
    assert client.post("/api/reset").json()["cleared"] is True


def test_ocp_limit_validation_and_websocket_streaming():
    client = _make_client()

    with client.websocket_connect(f"{LOCAL_WS}/ws/events") as ws:
        first = ws.receive_json()
        assert first["type"] == "state_snapshot"
        assert first["payload"]["backend_mode"] == "SIMULATED"

        # Load preset via REST -> WS must receive event & updated snapshot
        r = client.post("/api/presets/erc_fault_demo")
        assert r.status_code == 200
        seen_types = set()
        for _ in range(3):
            msg = ws.receive_json()
            seen_types.add(msg["type"])
            if "state_snapshot" in seen_types and "event" in seen_types:
                break
        assert "event" in seen_types
        assert "state_snapshot" in seen_types

        # Bad OCP value returns 400
        bad_ocp = client.post(
            "/api/rails",
            json={"bay_id": "D0", "rail_name": "VDD_DIG", "voltage_v": 3.3, "current_limit_a": 9.9},
        )
        assert bad_ocp.status_code == 400


def test_live_ngspice_and_iverilog_instruments():
    client = _make_client()
    assert client.post("/api/presets/opamp_feedback_lab").status_code == 200
    assert client.post("/api/energize").json()["result"]["energized"] is True

    # 1. Live Op-Amp ngspice capture (2-point fast sweep)
    op = client.post("/api/instruments/scope", json={"mode": "opamp_parasitics", "rf_ohms_list": [2000, 47000]})
    assert op.status_code == 200
    op_data = op.json()
    assert op_data["experiment"] == "opamp_matrix_parasitics"
    assert len(op_data["cases"]) == 2
    assert op_data["live_board_context"]["power_enabled"] is True

    # 2. Live I2C ngspice capture
    i2c = client.post("/api/instruments/scope", json={"mode": "i2c", "pullup_ohms": 2200, "bus_freq_hz": 400000})
    assert i2c.status_code == 200
    assert len(i2c.json()["scenarios"]) == 2

    # 3. Live 2-port Co-Sim ngspice capture
    cosim = client.post("/api/instruments/scope", json={"mode": "cosim"})
    assert cosim.status_code == 200
    assert cosim.json()["cosim_max_complex_error_pct"] < 0.01

    # 4. Live PSRR replay ngspice capture
    psrr = client.post("/api/instruments/scope", json={"mode": "psrr_replay"})
    assert psrr.status_code == 200
    assert psrr.json()["attenuation_db"] > 40.0

    # 5. Live Adaptive Fuzzer + explicit SOA trip check
    soa = client.post("/api/instruments/fuzzer", json={"soa_max_a": 2.2, "test_soa_trip": True})
    assert soa.status_code == 200
    assert soa.json()["soa_tripped"] is True

    fuzz = client.post(
        "/api/instruments/fuzzer",
        json={"i_min": 0.1, "i_max": 2.0, "coarse_points": 6, "zoom_points": 8, "soa_max_a": 2.2},
    )
    assert fuzz.status_code == 200
    assert fuzz.json()["soa_tripped"] is False
    assert fuzz.json()["eval_count"] == 14

    # 6. Live iverilog Logic Analyzer capture
    la = client.post("/api/instruments/logic-analyzer", json={"include_yosys_stats": False})
    assert la.status_code == 200
    la_data = la.json()
    assert la_data["experiment"] == "fpga_logic_analyzer"
    assert len(la_data["trace"]) >= 40
    assert any("ALL FPGA CROSSBAR TESTS PASSED" in ln for ln in la_data["stdout_lines"])

    # Confirm SOA_TRIP and SIM events are present in /api/events
    ev = client.get("/api/events").json()["events"]
    severities = {e["severity"] for e in ev}
    assert "SOA_TRIP" in severities
    assert "SIM" in severities


# ---------------------------------------------------------------------------
# Phase 0.7 (#29): localhost origin / Host / session-token hardening
# ---------------------------------------------------------------------------


def test_p07_cors_allowlist_no_wildcard_no_credentials():
    client = _make_client()

    ok = client.get("/api/health", headers={"Origin": STUDIO_ORIGIN})
    assert ok.status_code == 200
    assert ok.headers.get("access-control-allow-origin") == STUDIO_ORIGIN
    assert "access-control-allow-credentials" not in ok.headers
    assert ok.json()["security"]["token_required"] is False

    evil_read = client.get("/api/state", headers={"Origin": "https://evil.example"})
    # Reads are not CSRF-able, but the browser gets no CORS grant to see the response
    assert "access-control-allow-origin" not in evil_read.headers

    pre = client.options(
        "/api/energize",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert pre.status_code == 400
    assert "access-control-allow-origin" not in pre.headers

    with pytest.raises(ValueError):
        SecurityConfig.from_env(allowed_origins=["*"], api_token="")


def test_p07_cross_site_state_changes_and_dns_rebinding_blocked():
    client = _make_client()

    # Simple cross-site POST (no preflight) must never reach the bench
    for path in ("/api/energize", "/api/reset", "/api/presets/erc_fault_demo"):
        r = client.post(path, headers={"Origin": "https://evil.example"})
        assert r.status_code == 403, path
    r = client.post("/api/energize", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = client.delete("/api/tiles/D0", headers={"Origin": "null"})
    assert r.status_code == 403
    assert client.get("/api/state").json()["power_enabled"] is False

    # Same-origin Studio & non-browser (no Origin) clients still work
    assert client.post("/api/reset", headers={"Origin": STUDIO_ORIGIN}).status_code == 200
    assert client.post("/api/reset").status_code == 200

    # DNS rebinding: attacker hostname resolving to 127.0.0.1
    rebind = client.get("/api/state", headers={"Host": "attacker.example:8000"})
    assert rebind.status_code == 403
    assert client.get("/api/health", headers={"Host": "localhost:8000"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "[::1]:8000"}).status_code == 200

    # Cross-site WebSocket hijacking is refused at the handshake
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"{LOCAL_WS}/ws/events", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_json()
    with client.websocket_connect(f"{LOCAL_WS}/ws/events", headers={"Origin": STUDIO_ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "state_snapshot"


def test_p07_optional_session_token():
    client = _make_client(SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token="s3cret-token"))

    assert client.get("/api/health").status_code == 200  # liveness probe stays open
    assert client.get("/api/health").json()["security"]["token_required"] is True
    assert client.get("/api/state").status_code == 403
    assert client.post("/api/energize").status_code == 403
    assert client.get("/api/state", headers={"X-Tessera-Token": "wrong"}).status_code == 403
    assert client.get("/api/state", headers={"X-Tessera-Token": "s3cret-token"}).status_code == 200

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"{LOCAL_WS}/ws/events") as ws:
            ws.receive_json()
    with client.websocket_connect(f"{LOCAL_WS}/ws/events?token=s3cret-token") as ws:
        assert ws.receive_json()["type"] == "state_snapshot"


def test_every_preset_loads_with_known_tiles():
    """Every catalog preset must reference real tiles and load cleanly (regression: INA240_CSA)."""
    client = _make_client()
    cat = client.get("/api/catalog").json()
    tile_ids = {t["part_id"] if isinstance(t, dict) else t for t in cat["tiles"]}
    for preset in cat["presets"]:
        r = client.post(f"/api/presets/{preset['id']}")
        assert r.status_code == 200, (preset["id"], r.text)
        seated = r.json()["state"]["seated_tiles"]
        assert seated, preset["id"]
        for bay, tile in seated.items():
            assert tile["part_id"] in tile_ids, (preset["id"], bay, tile["part_id"])

    r = client.post("/api/presets/mixed_signal_buck")
    state = r.json()["state"]
    assert state["seated_tiles"]["A1"]["part_id"] == "INA219_CSA"
    assert state["erc"]["passed"] is True


def test_refused_requests_carry_structured_errors():
    """Every refusal keeps the plain ``detail`` and adds code, hint, refs and fix actions (errors.py)."""
    client = _make_client()
    assert client.post("/api/presets/opamp_feedback_lab").status_code == 200
    bay = next(iter(client.get("/api/state").json()["seated_tiles"]))
    assert client.post("/api/energize").json()["result"]["energized"] is True

    r = client.post("/api/rails", json={"bay_id": bay, "rail_name": "GND", "voltage_v": 0.0})
    assert r.status_code == 409
    body = r.json()
    assert body["detail"].startswith("Hardware interlock active")
    err = body["error"]
    assert err["code"] == "INTERLOCK_ENERGIZED" and err["blocking"] is True
    assert err["refs"]["bays"] == [bay]
    assert {a["id"] for a in err["actions"]} >= {"de_energize", "de_energize_retry"}
    assert err["hint"]

    r = client.delete("/api/nets/NOPE")
    assert r.status_code == 409 and r.json()["error"]["refs"]["nets"] == ["NOPE"]
    # undo is interlocked like the edit it reverts, and says so the same way
    r = client.post("/api/history/undo")
    assert r.status_code == 409 and r.json()["error"]["code"] == "INTERLOCK_ENERGIZED"
    assert client.post("/api/de-energize").status_code == 200

    empty = next(b for b in client.get("/api/catalog").json()["board_spec"]["bays"] if b not in client.get("/api/state").json()["seated_tiles"])
    r = client.put(f"/api/tiles/{empty}/pin-labels", json={"labels": {"1": "X"}})
    assert r.status_code == 400
    err = r.json()["error"]
    assert err["code"] == "BAY_EMPTY" and err["blocking"] is False and err["refs"]["bays"] == [empty]

    r = client.post("/api/design/place", json={"refs": None, "apply": True})
    assert r.status_code == 400 and r.json()["error"]["code"] == "NO_DESIGN"
    assert r.json()["error"]["actions"][0]["id"] == "open_import"


def test_board_profile_switch_and_interlock(board_profile):
    client = _make_client()
    other = "rev1" if board_profile == "tessera-24" else "tessera-24"
    assert client.get("/api/state").json()["board_profile"] == board_profile
    assert client.post("/api/board-profile", json={"profile_id": "nope"}).status_code == 400

    r = client.post("/api/board-profile", json={"profile_id": other})
    assert r.status_code == 200
    assert r.json()["state"]["board_profile"] == other
    assert client.get("/api/catalog").json()["board_spec"]["profile_id"] == other

    # Interlock: no profile change while energized.
    assert client.post("/api/presets/opamp_feedback_lab").status_code == 200
    assert client.post("/api/energize").json()["result"]["energized"] is True
    assert client.post("/api/board-profile", json={"profile_id": board_profile}).status_code == 409
    client.post("/api/de-energize")
    assert client.post("/api/board-profile", json={"profile_id": board_profile}).status_code == 200


def test_24_bay_far_bays_route_and_pass_erc(board_profile):
    if board_profile != "tessera-24":
        pytest.skip("24-bay only")
    client = _make_client()
    for bay, part in (("D0", "RP2040_XIAO"), ("D8", "BME280_I2C"), ("A0", "OPA172_OPAMP"), ("A8", "PASSIVE_RC_PAIR")):
        assert client.post("/api/tiles", json={"bay_id": bay, "part_id": part}).status_code == 200
    for bay in ("D0", "D8"):
        assert client.post("/api/rails", json={"bay_id": bay, "rail_name": "VDD_DIG", "voltage_v": 3.3}).status_code == 200
        assert client.post("/api/rails", json={"bay_id": bay, "rail_name": "GND", "voltage_v": 0.0}).status_code == 200
    for rail, v in (("VPOS", 5.0), ("GND", 0.0)):
        assert client.post("/api/rails", json={"bay_id": "A0", "rail_name": rail, "voltage_v": v}).status_code == 200
    nets = [
        {"name": "SDA", "endpoints": [["D0", 1], ["D8", 1]], "net_class": "OPEN_DRAIN", "max_voltage_v": 3.3},
        {"name": "SCL", "endpoints": [["D0", 2], ["D8", 2]], "net_class": "OPEN_DRAIN", "max_voltage_v": 3.3},
        {"name": "FB", "endpoints": [["A0", 2], ["A8", 2], ["SCOPE_CH9", "IN"]], "max_voltage_v": 5.0},
    ]
    for n in nets:
        assert client.post("/api/nets", json=n).status_code == 200
    route = client.post("/api/route").json()["routing"]
    assert route["success"] is True, route["failed_nets"]
    allocs = {a["net_name"]: a["resource"] for a in route["allocations"]}
    assert set(allocs) == {"SDA", "SCL", "FB"}
    erc = client.post("/api/erc").json()["erc"]
    assert erc["passed"] is True, erc


def test_dual_fan_demo_preset(board_profile):
    """Dual-fan reference design (docs/designs/dual-fan-demo): 24-bay only, one intended ERC fault."""
    client = _make_client()
    listed = {p["id"] for p in client.get("/api/catalog").json()["presets"]}
    if board_profile != "tessera-24":
        assert "dual_fan_demo" not in listed
        r = client.post("/api/presets/dual_fan_demo")
        assert r.status_code == 400 and "tessera-24" in r.text
        return

    assert "dual_fan_demo" in listed
    state = client.post("/api/presets/dual_fan_demo").json()["state"]
    assert len(state["seated_tiles"]) == 18  # 20 bays: two 2U tiles span D0+D1 and D3+D4
    routing = state["routing"]
    assert routing["success"] is True, routing["failed_nets"]
    # The only ERC errors are the missing 1.8 V <-> 3.3 V level shifter on the SHT40's I2C pins.
    errs = state["erc"]["errors"]
    assert {(e["code"], e["bay_id"], e["net_name"]) for e in errs} == {
        ("PIN_ESD_OVERVOLTAGE", "D2", "I2C_SDA"),
        ("PIN_ESD_OVERVOLTAGE", "D2", "I2C_SCL"),
    }
    blocked = client.post("/api/energize").json()
    assert blocked["result"]["energized"] is False

    # Documented fix: run the SHT40 at 3.3 V, then ERC passes and the bench energizes.
    assert client.post("/api/rails", json={"bay_id": "D2", "rail_name": "VDD_DIG", "voltage_v": 3.3}).status_code == 200
    client.post("/api/route")
    erc = client.post("/api/erc").json()["erc"]
    assert erc["passed"] is True, erc
    assert erc["warnings"] == []

    # Soft start off: the 5 A supply sits in current limit while the buck input caps charge.
    # The preset marks that as an expected transient, so it energizes with a warning.
    en = client.post("/api/energize").json()
    assert en["result"]["energized"] is True
    pu = en["result"]["power_up"]
    assert pu["peak_a"] == pytest.approx(5.0) and 0.2 < pu["cc_ms"] < 1.0
    codes = [w["code"] for w in en["result"]["erc_warnings"]]
    assert codes == ["EXPECTED_TRANSIENT"]
    assert any(w["code"] == "EXPECTED_TRANSIENT" for w in en["state"]["erc"]["warnings"])
    assert en["state"]["supply"]["settings"]["soft_start"] is False

    # Supply settings are interlocked like rails.
    assert client.post("/api/supply", json={"soft_start": True}).status_code == 409
    client.post("/api/de-energize")

    # Soft start on: the peak stays under the limit, no warning.
    r = client.post("/api/supply", json={"soft_start": True, "ramp_ms": 5.0})
    assert r.status_code == 200
    en = client.post("/api/energize").json()
    assert en["result"]["energized"] is True
    assert en["result"]["power_up"]["peak_a"] < 1.0
    assert en["result"]["power_up"]["cc_ms"] == 0
    assert en["result"]["erc_warnings"] == []
    client.post("/api/de-energize")

    # Soft start off and no expected-transient rule: the same inrush trips the supply.
    assert client.post("/api/supply", json={"soft_start": False, "expected_transients": []}).status_code == 200
    en = client.post("/api/energize").json()
    assert en["result"]["energized"] is False and en["result"]["supply_trip"] is True
    assert [e["code"] for e in en["result"]["erc_errors"]] == ["SUPPLY_OCP_TRIP"]
    assert en["state"]["power_enabled"] is False
    assert client.post("/api/supply", json={"ramp_ms": 50}).status_code == 400


# ---------------------------------------------------------------------------
# 0.10 stage 1 (#43): simulate imported SPICE decks as-is
# ---------------------------------------------------------------------------

FIXTURES = REPO_ROOT / "virtual-bench" / "tests" / "fixtures"


def _deck_payload(**extra):
    return {
        "deck_name": "buck_opamp.cir",
        "files": {
            "buck_opamp.cir": (FIXTURES / "buck_opamp.cir").read_text(encoding="utf-8"),
            "opamp_macro.lib": (FIXTURES / "opamp_macro.lib").read_text(encoding="utf-8"),
        },
        **extra,
    }


def test_spice_run_imported_deck(board_profile):
    client = _make_client()
    res = client.post("/api/spice/run", json=_deck_payload(signals=["v5", "amp"], max_points=500))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["measurements"]["ratio"] == pytest.approx(0.5, abs=0.005)
    tran = data["results"][0]
    assert {v["name"] for v in tran["vectors"]} == {"v(v5)", "v(amp)"}
    assert all(len(v["x"]) <= 500 for v in tran["vectors"])
    assert client.get("/api/state").json()["sim_busy"] is False
    msgs = [e["message"] for e in client.get("/api/events").json()["events"]]
    assert any("buck_opamp.cir" in m and "finished" in m for m in msgs)


def test_spice_run_rejects_control_blocks_and_missing_includes(board_profile):
    client = _make_client()
    bad = _deck_payload()
    bad["files"]["buck_opamp.cir"] += "\n.control\nshell echo pwned\n.endc\n"
    res = client.post("/api/spice/run", json=bad)
    assert res.status_code == 400 and ".control" in res.json()["detail"]

    missing = _deck_payload()
    del missing["files"]["opamp_macro.lib"]
    res = client.post("/api/spice/run", json=missing)
    assert res.status_code == 400 and "opamp_macro.lib" in res.json()["detail"]


def test_spice_run_is_refused_while_another_simulation_runs(board_profile, monkeypatch):
    app = create_app(
        SimulatedBackend(load_default_preset=False, board_profile=board_profile),
        serve_static=False,
        security=SecurityConfig.from_env(allowed_origins=None, allowed_hosts=None, api_token=""),
    )
    backend = app.state.backend
    monkeypatch.setattr(backend._sim_lock, "locked", lambda: True)
    res = TestClient(app, base_url=LOCAL_BASE).post("/api/spice/run", json=_deck_payload())
    assert res.status_code == 409


def test_spice_run_reports_ngspice_failures(board_profile):
    client = _make_client()
    deck = "voltage source loop\nV1 a 0 1\nV2 a 0 2\nR1 a 0 1k\n.tran 1u 1m\n.end\n"
    res = client.post("/api/spice/run", json={"deck_name": "d.cir", "files": {"d.cir": deck}})
    assert res.status_code == 422
    assert "did not converge" in res.json()["detail"]
    assert client.get("/api/state").json()["sim_busy"] is False


# ---------------------------------------------------------------------------
# ADR-002 stage 2 (#44): design IR import, auto placement and wiring
# ---------------------------------------------------------------------------

DUAL_FAN_DECK = REPO_ROOT / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"
DUAL_FAN_BLANK_TILES = {r: "BLANK" for r in ("XLDO1", "XLDO3", "XDRV1", "XDRV2", "XLS")}


def _import_dual_fan(client: TestClient) -> dict:
    r = client.post(
        "/api/design/import",
        json={"make_tiles": True, "main": "dual_fan_demo.cir", "files": {"dual_fan_demo.cir": DUAL_FAN_DECK.read_text(encoding="utf-8")}},
    )
    assert r.status_code == 200, r.text
    # the reference results reserve blank tiles for the five parts with no tile (LDOs, fan drivers,
    # level shifter); left SKIPPED they take no bay and the split changes
    r = client.post("/api/design/settings", json={"overrides": dict(DUAL_FAN_BLANK_TILES)})
    assert r.status_code == 200, r.text
    return r.json()["design"]


def test_design_import_place_and_workspace_round_trip(board_profile):
    client = _make_client()
    assert client.get("/api/design").json() == {"design": None}
    assert client.post("/api/design/place", json={}).status_code == 400

    view = _import_dual_fan(client)
    assert view["summary"]["top_level_parts"] == 50
    assert view["map"]["summary"]["classes"]["TILE"] == 16
    assert client.get("/api/state").json()["active_design"] is None

    r = client.post("/api/design/place", json={"apply": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["routing"]["success"], body["routing"]["failed"]
    assert body["erc"]["passed"], body["erc"]["errors"]
    assert body["state"]["active_design"] == "dual_fan_demo"
    assert body["state"]["seated_tiles"], "placement put no tiles on the board"
    assert body["design"]["placement"]["profile"] == board_profile

    deck = client.get("/api/design/deck").json()
    assert deck["deck"].lower().rstrip().endswith(".end")

    ws = client.get("/api/design/workspace").json()["workspace"]
    assert ws["format"] == "tessera.design_workspace"

    # Restore into a fresh daemon (what "Open project" does).
    other = _make_client()
    r = other.put("/api/design/workspace", json={"workspace": ws})
    assert r.status_code == 200, r.text
    assert r.json()["design"]["map"]["summary"] == view["map"]["summary"]

    assert client.delete("/api/design").json() == {"design": None}
    assert client.get("/api/state").json()["active_design"] is None


def test_design_settings_overrides(board_profile):
    client = _make_client()
    view = _import_dual_fan(client)
    tile = next(p for p in view["map"]["parts"] if p["cls"] == "TILE")
    r = client.post("/api/design/settings", json={"overrides": {tile["ref"]: "SIM_ONLY"}, "rail_voltages": {"v3v3": 3.3}})
    assert r.status_code == 200, r.text
    part = next(p for p in r.json()["design"]["map"]["parts"] if p["ref"] == tile["ref"])
    assert part["cls"] == "SIM_ONLY" and part["override"]
    assert client.post("/api/design/settings", json={"overrides": {tile["ref"]: "NOPE"}}).status_code == 400


def test_design_place_refused_while_energized(board_profile):
    client = _make_client()
    _import_dual_fan(client)
    for group in ("XINA", "XTIA"):  # the loop ICs ride on project tiles: assemble and register them first
        assert client.post("/api/design/project-tiles", json={"group": group}).status_code == 200
    assert client.post("/api/design/place", json={"apply": True}).status_code == 200
    # Hard power-up of the placed design hits the 5 A supply limit (bulk caps); soft start avoids the trip.
    assert client.post("/api/supply", json={"soft_start": True, "ramp_ms": 5.0}).status_code == 200
    assert client.post("/api/energize").json()["result"]["energized"] is True
    assert client.post("/api/design/place", json={}).status_code == 409


def test_project_tile_workflow_gates_energize():
    """ADR-003 §4b: build sheet -> register -> the bench checks the tile before power-up."""
    client = _make_client()
    _import_dual_fan(client)
    view = client.get("/api/design/project-tiles").json()["project_tiles"]
    groups = {g["group"]: g for g in view["groups"]}
    assert set(groups) == {"XINA", "XTIA"} and view["enabled"] is True
    ina = groups["XINA"]
    assert ina["status"] == "planned" and ina["base_tile"] == "OPA4172_QUAD" and ina["board"] == "preset_cell"
    assert {p["name"] for p in ina["pins"].values()} == {"IN+", "IN-", "REF", "OUT"}
    gain = next(x["gain"] for x in ina["expected"] if x["from"] == "IN+")
    assert gain == pytest.approx(1 + 2 * 49.9e3 / 150, rel=1e-3)
    sheet = client.get("/api/design/project-tiles/build-sheet").json()
    assert sheet["name"].endswith("_build_sheet.md") and "XINA.RG" in sheet["markdown"]

    # S1 of the split holds both loop ICs; seat it before anything is registered
    part = client.post("/api/design/partition", json={}).json()["design"]["partition"]
    s_idx = next(s["index"] for s in part["subccts"] if "XINA.XU1" in s["refs"])
    assert client.post(f"/api/design/subcct/{s_idx}/load").status_code == 200
    assert client.post("/api/supply", json={"soft_start": True, "ramp_ms": 5.0}).status_code == 200
    res = client.post("/api/energize").json()["result"]
    assert res["energized"] is False
    assert {e["code"] for e in res["erc_errors"]} == {"PROJECT_TILE_UNREGISTERED"}

    # registered with a wrong gain resistor: the tile seats, but the loop check blocks power-up
    r = client.post("/api/design/project-tiles", json={"group": "XINA", "values": {"XINA.RG": 330.0}, "height_mm": 12})
    assert r.status_code == 200, r.text
    bad = r.json()["record"]
    assert bad["id"].startswith("PRJ-") and bad["height_mm"] == 12
    assert client.post("/api/design/project-tiles", json={"group": "XTIA"}).status_code == 200
    assert client.post(f"/api/design/subcct/{s_idx}/load").status_code == 200
    res = client.post("/api/energize").json()["result"]
    assert res["energized"] is False
    msgs = " ".join(e["message"] for e in res["erc_errors"])
    assert {e["code"] for e in res["erc_errors"]} == {"PROJECT_TILE_MISMATCH"} and "XINA.RG" in msgs

    # rebuilt with the right part and registered again: a new ID, and the bench powers up
    good = client.post("/api/design/project-tiles", json={"group": "XINA"}).json()["record"]
    assert good["id"] != bad["id"] and good["supersedes"] == bad["id"]
    assert client.post(f"/api/design/subcct/{s_idx}/load").status_code == 200
    res = client.post("/api/energize").json()["result"]
    assert res["energized"] is True, res.get("erc_errors")
    assert {c["tile"] for c in res["project_tile_check"]} >= {good["id"]}
    assert client.post("/api/de-energize").status_code == 200

    # the records survive save / reload
    ws = client.get("/api/design/workspace").json()["workspace"]
    assert [r["id"] for r in ws["project_tiles"]][-1] == good["id"]
    other = _make_client()
    restored = other.put("/api/design/workspace", json={"workspace": ws}).json()["design"]["project_tiles"]
    assert {g["group"]: g["status"] for g in restored["groups"]} == {"XINA": "ok", "XTIA": "ok"}


def test_pin_labels_are_display_only(board_profile):
    """Renamed pins show in the snapshot, survive energize, and never touch nets, routes or ERC."""
    client = _make_client()
    assert client.post("/api/presets/opamp_feedback_lab").status_code == 200
    before = client.get("/api/state").json()
    assert before["pin_labels"] == {}
    canon = before["seated_tiles"]["A0"]["pins"]["6"]["name"]

    r = client.put("/api/tiles/A0/pin-labels", json={"labels": {"6": "  Vout  amp ", "3": "Vin"}})
    assert r.status_code == 200, r.text
    st = r.json()["state"]
    assert st["pin_labels"] == {"A0": {"3": "Vin", "6": "Vout amp"}}
    assert st["seated_tiles"]["A0"]["pins"]["6"]["name"] == canon  # the canonical name stays
    assert st["nets"] == before["nets"] and st["erc"] == before["erc"]
    assert st["routing"]["allocations"] == before["routing"]["allocations"]
    assert any("Renamed pins on A0" in e["message"] for e in st["recent_events"])

    # cosmetic, so allowed while energized
    assert client.post("/api/energize").json()["result"]["energized"] is True
    r = client.put("/api/tiles/A0/pin-labels", json={"labels": {"3": ""}})
    assert r.status_code == 200 and r.json()["state"]["pin_labels"] == {"A0": {"6": "Vout amp"}}
    assert client.post("/api/de-energize").status_code == 200

    # a label equal to the canonical name is no alias
    r = client.put("/api/tiles/A0/pin-labels", json={"labels": {"6": canon}})
    assert r.json()["state"]["pin_labels"] == {}

    # bad input changes nothing
    client.put("/api/tiles/A0/pin-labels", json={"labels": {"6": "OUT1"}})
    assert client.put("/api/tiles/A0/pin-labels", json={"labels": {"3": "ok", "99": "x"}}).status_code == 400
    assert client.put("/api/tiles/A0/pin-labels", json={"labels": {"3": "x" * 25}}).status_code == 400
    assert client.put("/api/tiles/A0/pin-labels", json={"labels": {"IN": "x"}}).status_code == 422
    assert client.put("/api/tiles/A5/pin-labels", json={"labels": {"1": "x"}}).status_code == 400  # empty bay
    assert client.get("/api/state").json()["pin_labels"] == {"A0": {"6": "OUT1"}}

    # re-seating the same part keeps the labels; another part or removal drops them
    assert client.post("/api/tiles", json={"bay_id": "A0", "part_id": "OPA172_OPAMP"}).status_code == 200
    assert client.get("/api/state").json()["pin_labels"] == {"A0": {"6": "OUT1"}}
    assert client.delete("/api/tiles/A0").status_code == 200
    assert client.get("/api/state").json()["pin_labels"] == {}


def test_project_tile_pin_labels_live_on_the_record():
    """Labels written to a registered project tile keep its ID, show wherever it is seated,
    carry over to a re-registration and survive save / reload."""
    client = _make_client()
    _import_dual_fan(client)
    rec = client.post("/api/design/project-tiles", json={"group": "XINA"}).json()["record"]
    assert client.post("/api/design/project-tiles", json={"group": "XTIA"}).status_code == 200
    pin_in = next(k for k, v in rec["pins"].items() if v["name"] == "IN+")
    pin_nc = next(str(n) for n in range(1, 9) if str(n) not in rec["pins"])

    part = client.post("/api/design/partition", json={}).json()["design"]["partition"]
    s_idx = next(s["index"] for s in part["subccts"] if "XINA.XU1" in s["refs"])
    st = client.post(f"/api/design/subcct/{s_idx}/load").json()["state"]
    bay = next(b for b, t in st["seated_tiles"].items() if t["part_id"] == rec["id"])

    r = client.put(f"/api/design/project-tiles/{rec['id']}/pin-labels", json={"labels": {pin_in: "Thermistor+"}})
    assert r.status_code == 200, r.text
    assert r.json()["record"]["id"] == rec["id"] and r.json()["record"]["pins"][pin_in]["label"] == "Thermistor+"
    st = client.get("/api/state").json()
    assert st["seated_tiles"][bay]["pins"][pin_in]["label"] == "Thermistor+"
    assert st["seated_tiles"][bay]["pins"][pin_in]["name"] == "IN+"
    cat = {t["part_id"]: t for t in client.get("/api/catalog").json()["tiles"]}
    assert cat[rec["id"]]["pins"][pin_in]["label"] == "Thermistor+"
    assert client.put(f"/api/design/project-tiles/{rec['id']}/pin-labels", json={"labels": {pin_nc: "x"}}).status_code == 400
    assert client.put("/api/design/project-tiles/PRJ-NOPE/pin-labels", json={"labels": {pin_in: "x"}}).status_code == 400

    # the record still passes the pre-power check, and a re-registration keeps the label
    view = client.get("/api/design/project-tiles").json()["project_tiles"]
    assert next(g for g in view["groups"] if g["group"] == "XINA")["status"] == "ok"
    again = client.post("/api/design/project-tiles", json={"group": "XINA"}).json()["record"]
    assert again["id"] != rec["id"] and again["pins"][pin_in]["label"] == "Thermistor+"

    ws = client.get("/api/design/workspace").json()["workspace"]
    other = _make_client()
    restored = other.put("/api/design/workspace", json={"workspace": ws}).json()["design"]["project_tiles"]
    xina = next(g for g in restored["groups"] if g["group"] == "XINA")
    assert xina["record"]["pins"][pin_in]["label"] == "Thermistor+"


def test_design_partition_api_and_persistence(board_profile):
    client = _make_client()
    assert client.post("/api/design/partition", json={}).status_code == 400  # nothing imported
    _import_dual_fan(client)
    r = client.post("/api/design/partition", json={})
    assert r.status_code == 200, r.text
    part = r.json()["design"]["partition"]
    assert part["profile"] == board_profile and part["method"] == "auto"
    assert part["subccts"] and part["assign"]
    # ADR-003 project tiles keep the INA loop on one tile, so it fits both profiles
    assert part["feasible"], part["issues"]
    if board_profile == "rev1":
        r = client.post("/api/design/partition", json={"project_tiles": False})
        assert not r.json()["design"]["partition"]["feasible"]  # loops through the matrix need more than 3 analog bays
        r = client.post("/api/design/partition", json={"project_tiles": True})
        part = r.json()["design"]["partition"]

    # manual move: re-checked, method becomes manual
    ref = next(iter(sorted(part["assign"])))
    assign = dict(part["assign"])
    assign[ref] = max(s["index"] for s in part["subccts"]) + 1
    r = client.post("/api/design/partition", json={"assign": assign, "verify": False})
    assert r.status_code == 200, r.text
    manual = r.json()["design"]["partition"]
    assert manual["method"] == "manual"

    # survives save / reload
    ws = client.get("/api/design/workspace").json()["workspace"]
    other = _make_client()
    restored = other.put("/api/design/workspace", json={"workspace": ws}).json()["design"]["partition"]
    assert restored["assign"] == manual["assign"]

    # changing a part class invalidates the partition
    r = client.post("/api/design/settings", json={"overrides": {}})
    assert r.json()["design"]["partition"] is None


TWO_STAGE = REPO_ROOT / "virtual-bench" / "tests" / "fixtures" / "two_stage_buck.cir"


def test_design_import_is_staged():
    """Import stages (part-identity research, section 6): read -> confirm -> make tiles -> Studio-ise."""
    client = _make_client()
    deck = TWO_STAGE.read_text(encoding="utf-8")
    r = client.post("/api/design/import", json={"main": "two_stage_buck.cir", "files": {"two_stage_buck.cir": deck}})
    assert r.status_code == 200, r.text
    d = r.json()["design"]
    assert d["stage"] == "read" and d["map"] is None and d["partition"] is None
    refs = {p["ref"] for p in d["netlist"]["parts"]}
    assert len(refs) == d["summary"]["top_level_parts"]
    assert all(n["pins"] for n in d["netlist"]["nets"])
    assert any(n["ground"] for n in d["netlist"]["nets"])

    # Studio-ise steps wait for tiles; tiles wait for the user to confirm the netlist
    for call in (lambda: client.post("/api/design/place", json={}), lambda: client.post("/api/design/partition", json={}),
                 lambda: client.post("/api/design/evaluate", json={}), lambda: client.get("/api/design/report"),
                 lambda: client.get("/api/design/project-tiles")):
        r = call()
        assert r.status_code == 400, r.text
        assert r.json()["error"]["code"] == "DESIGN_NOT_TILED"
        assert r.json()["error"]["actions"][0]["id"] == "open_import"
    r = client.post("/api/design/tiles")
    assert r.status_code == 400 and r.json()["error"]["code"] == "DESIGN_NOT_CONFIRMED"
    # settings and Simulate as-is's IR deck work before tiles
    assert client.post("/api/design/settings", json={"rail_voltages": {"vin": 12.0}}).status_code == 200
    assert client.get("/api/design/deck").status_code == 200

    d = client.post("/api/design/confirm", json={}).json()["design"]
    assert d["stage"] == "confirmed" and d["map"] is None
    d = client.post("/api/design/tiles").json()["design"]
    assert d["stage"] == "tiled" and d["map"]["summary"]["parts"] > 0
    assert d["rail_voltages"] == {"vin": 12.0}
    assert client.post("/api/design/partition", json={}).json()["design"]["partition"]["feasible"]

    # each stage is one undo step
    assert client.post("/api/history/undo").json()["design"]["partition"] is None
    assert client.post("/api/history/undo").json()["design"]["stage"] == "confirmed"
    assert client.post("/api/history/redo").json()["design"]["stage"] == "tiled"

    # going back to the netlist check drops tiles; the saved workspace keeps the stage
    d = client.post("/api/design/confirm", json={"confirmed": False}).json()["design"]
    assert d["stage"] == "read" and d["map"] is None
    ws = client.get("/api/design/workspace").json()["workspace"]
    assert ws["stage"] == "read"
    # a workspace saved before the stages existed opens as tiled
    del ws["stage"]
    d = client.put("/api/design/workspace", json={"workspace": ws}).json()["design"]
    assert d["stage"] == "tiled" and d["map"] is not None


def test_subcct_load_and_deck(board_profile):
    client = _make_client()
    assert client.post("/api/design/subcct/1/load").status_code == 400  # nothing imported
    r = client.post("/api/design/import", json={"make_tiles": True, "main": "two_stage_buck.cir",
                                                "files": {"two_stage_buck.cir": TWO_STAGE.read_text(encoding="utf-8")}})
    assert r.status_code == 200, r.text
    assert client.post("/api/design/subcct/1/load").status_code == 400  # not split yet
    part = client.post("/api/design/partition", json={}).json()["design"]["partition"]
    assert part["feasible"], part["issues"]
    for sc in part["subccts"]:
        r = client.post(f"/api/design/subcct/{sc['index']}/load")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["routing"]["success"] and body["erc"]["passed"]
        assert body["state"]["active_design"] == f"two_stage_buck · S{sc['index']}"
        deck = client.get(f"/api/design/subcct/{sc['index']}/deck", params={"mode": "matrix"}).json()
        assert deck["name"].endswith("_matrix.cir") and "XMATRIX" in deck["text"]
        ideal = client.get(f"/api/design/subcct/{sc['index']}/deck", params={"mode": "ideal"}).json()
        assert "XMATRIX" not in ideal["text"]
    assert client.post("/api/design/subcct/99/load").status_code == 400
    assert client.get("/api/design/subcct/1/deck", params={"mode": "nope"}).status_code == 400
    client.post("/api/energize")
    if client.get("/api/state").json()["power_enabled"]:
        assert client.post("/api/design/subcct/1/load").status_code == 409


def test_design_evaluate_scores_each_subcct(board_profile):
    """Stage 5 (#47): boundary replay against the whole design, kept in the project."""
    client = _make_client()
    assert client.post("/api/design/evaluate", json={}).status_code == 400  # nothing imported
    r = client.post("/api/design/import", json={"make_tiles": True, "main": "two_stage_buck.cir",
                                                "files": {"two_stage_buck.cir": TWO_STAGE.read_text(encoding="utf-8")}})
    assert r.status_code == 200, r.text
    assert client.post("/api/design/evaluate", json={}).status_code == 400  # not split yet
    client.post("/api/design/partition", json={})
    assert client.post("/api/design/evaluate", json={"analyses": [".control"]}).status_code == 422
    r = client.post("/api/design/evaluate", json={"analyses": [".tran 1u 3m"]})
    assert r.status_code == 200, r.text
    ev = r.json()["evaluation"]
    assert ev["format"] == "tessera.evaluation" and ev["subccts"]
    for sc in ev["subccts"]:
        assert sc["verdict"] in ("PASS", "WARN", "FAIL", "N/A")
        assert sc["runs"]["ideal"]["ok"] and sc["runs"]["matrix"]["ok"]
        assert sc["rows"]
    assert r.json()["design"]["evaluation"]["verdict"] == ev["verdict"]
    # kept in the workspace and restored with it
    ws = client.get("/api/design/workspace").json()["workspace"]
    other = _make_client()
    assert other.put("/api/design/workspace", json={"workspace": ws}).json()["design"]["evaluation"]["verdict"] == ev["verdict"]
    # a new split clears it
    assert client.post("/api/design/partition", json={}).json()["design"]["evaluation"] is None


def test_design_evaluate_keeps_the_ripple_band(board_profile):
    """The Δ audit's band filter: validated, used for the run, kept with the design and its project."""
    client = _make_client()
    r = client.post("/api/design/import", json={"make_tiles": True, "main": "two_stage_buck.cir",
                                                "files": {"two_stage_buck.cir": TWO_STAGE.read_text(encoding="utf-8")}})
    design = r.json()["design"]
    assert design["band"] == {"default": {"f_lo": None, "f_hi": 20e6}, "rows": {}}  # new designs: a scope's 20 MHz limit
    assert set(design["band_rows"]) == {"out_pp", "s1_pp"}  # PP rows only; AVG rows are not filtered
    client.post("/api/design/partition", json={})
    bad = {"default": {"f_lo": 1e6, "f_hi": 1e3}, "rows": {}}
    assert client.post("/api/design/evaluate", json={"band": bad}).status_code == 422
    band = {"default": {"f_lo": None, "f_hi": 20e6}, "rows": {"s1_pp": {"f_lo": None, "f_hi": None}}}
    r = client.post("/api/design/evaluate", json={"analyses": [".tran 1u 3m"], "band": band})
    assert r.status_code == 200, r.text
    assert r.json()["evaluation"]["band"] == band
    assert r.json()["design"]["band"] == band
    ws = client.get("/api/design/workspace").json()["workspace"]
    other = _make_client()
    assert other.put("/api/design/workspace", json={"workspace": ws}).json()["design"]["band"] == band


def test_design_recombine_and_report(board_profile):
    """Stage 6 (#48): recombined run on the boards, kept in the project, and the Markdown report."""
    client = _make_client()
    assert client.post("/api/design/recombine", json={}).status_code == 400  # nothing imported
    r = client.post("/api/design/import", json={"make_tiles": True, "main": "two_stage_buck.cir",
                                                "files": {"two_stage_buck.cir": TWO_STAGE.read_text(encoding="utf-8")}})
    assert r.status_code == 200, r.text
    assert client.post("/api/design/recombine", json={}).status_code == 400  # not split yet
    part = client.post("/api/design/partition", json={}).json()["design"]["partition"]
    r = client.post("/api/design/recombine", json={"analyses": [".tran 1u 3m"]})
    if not part["feasible"]:
        assert r.status_code == 400
        return
    assert r.status_code == 200, r.text
    rc = r.json()["recombination"]
    assert rc["format"] == "tessera.recombination" and rc["rows"]
    assert r.json()["design"]["recombination"]["verdict"] == rc["verdict"]
    rep = client.get("/api/design/report").json()
    assert rep["name"].endswith("_report.md") and "## Recombined" in rep["markdown"]
    ws = client.get("/api/design/workspace").json()["workspace"]
    other = _make_client()
    assert other.put("/api/design/workspace", json={"workspace": ws}).json()["design"]["recombination"]["verdict"] == rc["verdict"]
    assert client.post("/api/design/partition", json={}).json()["design"]["recombination"] is None


# ---------------------------------------------------------------------------
# Issue #67: progress and cancel for long ngspice jobs
# ---------------------------------------------------------------------------

SLOW_DECK = "slow rc\nV1 in 0 SIN(0 1 1meg)\nR1 in out 1k\nC1 out 0 1n\n.tran 1n 50m 0 1n\n.end\n"


def test_long_run_shows_progress_and_cancels(board_profile):
    import threading
    import time

    client = _make_client()
    assert client.post("/api/sim/cancel", json={}).json()["cancelled"] is False  # nothing running
    out = {}

    def run():
        out["res"] = client.post("/api/spice/run", json={"deck_name": "slow.cir", "files": {"slow.cir": SLOW_DECK}})

    th = threading.Thread(target=run)
    th.start()
    job = None
    for _ in range(100):
        job = client.get("/api/state").json().get("sim_job")
        if job:
            break
        time.sleep(0.05)
    assert job and job["kind"] == "deck" and job["state"] == "running" and job["total"] == 1
    assert client.post("/api/sim/cancel", json={"job_id": "someoneelse"}).json()["cancelled"] is False
    t0 = time.perf_counter()
    r = client.post("/api/sim/cancel", json={"job_id": job["id"]})
    assert r.status_code == 200 and r.json()["cancelled"] is True
    th.join(timeout=15)
    assert not th.is_alive() and time.perf_counter() - t0 < 5.0
    res = out["res"]
    assert res.status_code == 409 and res.headers.get("x-tessera-cancelled") == "1"
    assert "cancelled" in res.json()["detail"] and "Nothing was changed" in res.json()["detail"]
    st = client.get("/api/state").json()
    assert st["sim_busy"] is False and st["sim_job"] is None
    # the lock is free again: a normal run goes through
    assert client.post("/api/spice/run", json=_deck_payload()).status_code == 200


def test_cancelled_evaluation_keeps_the_previous_result(board_profile):
    import threading
    import time

    client = _make_client()
    client.post("/api/design/import", json={"make_tiles": True, "main": "two_stage_buck.cir",
                                            "files": {"two_stage_buck.cir": TWO_STAGE.read_text(encoding="utf-8")}})
    client.post("/api/design/partition", json={})
    first = client.post("/api/design/evaluate", json={"analyses": [".tran 1u 1m"]})
    assert first.status_code == 200, first.text
    verdict = first.json()["evaluation"]["verdict"]
    out = {}
    th = threading.Thread(target=lambda: out.update(
        res=client.post("/api/design/evaluate", json={"analyses": [".tran 1n 50m 0 1n"]})))
    th.start()
    job = None
    for _ in range(200):
        job = client.get("/api/state").json().get("sim_job")
        if job and job["total"] > 1:
            break
        time.sleep(0.05)
    assert job and job["kind"] == "evaluate" and job["label"] == "whole design" and job["done"] == 0
    client.post("/api/sim/cancel", json={})
    th.join(timeout=20)
    assert not th.is_alive() and out["res"].status_code == 409
    d = client.get("/api/design").json()["design"]
    assert d["evaluation"]["verdict"] == verdict
    assert d["evaluation"]["analyses"] == [".tran 1u 1m"]


def test_slow_sim_mode_lets_a_quick_run_be_cancelled(board_profile, monkeypatch):
    """--slow-sim (TESSERA_SIM_DELAY_S) holds each run back so Cancel can be tried on a fast machine."""
    import threading
    import time

    from studio.backend.simulated import sim_delay_from_env

    for raw, want in (("", 0.0), ("abc", 0.0), ("-2", 0.0), ("2.5", 2.5), ("999", 60.0)):
        monkeypatch.setenv("TESSERA_SIM_DELAY_S", raw)
        assert sim_delay_from_env() == want
    monkeypatch.setenv("TESSERA_SIM_DELAY_S", "30")
    client = _make_client()
    assert client.get("/api/health").json()["sim_delay_s"] == 30.0
    out = {}
    th = threading.Thread(target=lambda: out.update(res=client.post("/api/spice/run", json=_deck_payload())))
    th.start()
    job = None
    for _ in range(100):
        job = client.get("/api/state").json().get("sim_job")
        if job:
            break
        time.sleep(0.05)
    assert job and job["state"] == "running"
    time.sleep(0.3)
    assert th.is_alive()  # a deck that normally takes well under a second is still waiting
    t0 = time.perf_counter()
    assert client.post("/api/sim/cancel", json={}).json()["cancelled"] is True
    th.join(timeout=10)
    assert not th.is_alive() and time.perf_counter() - t0 < 3.0
    assert out["res"].status_code == 409 and out["res"].headers.get("x-tessera-cancelled") == "1"
    events = [e["message"] for e in client.get("/api/events").json()["events"]]
    assert any("Slow-sim test mode" in m for m in events)
    monkeypatch.delenv("TESSERA_SIM_DELAY_S")
    assert _make_client().get("/api/health").json()["sim_delay_s"] == 0.0


def test_modular_profile_serves_its_hierarchical_fabric():
    """ADR-004: the three-module board is a selectable profile with per-module and global lanes."""
    from studio.backend.simulated import SimulatedBackend
    import asyncio

    be = SimulatedBackend()
    asyncio.run(be.set_board_profile("tessera-24-modular"))
    cat = asyncio.run(be.get_catalog()) if hasattr(be, "get_catalog") else None
    spec = be._bench.spec
    assert spec.profile_id == "tessera-24-modular" and spec.hierarchical
    assert len(spec.bays) == 24 and spec.global_analog_lanes
    if cat is not None:
        bs = cat["board_spec"] if isinstance(cat, dict) else cat.board_spec
        assert bs["profile_id"] == "tessera-24-modular" and bs["fabric"] == "hierarchical"
        assert bs["global_lanes"]["num_abus"] == 16 and bs["bay_modules"]["A3"] == 1
