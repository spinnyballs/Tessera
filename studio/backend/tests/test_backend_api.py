"""Integration & contract tests for the Tessera BenchBackend FastAPI + WebSocket daemon."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.backend.app import create_app
from studio.backend.simulated import SimulatedBackend


def _make_client() -> TestClient:
    app = create_app(SimulatedBackend(load_default_preset=False), serve_static=False)
    return TestClient(app)


def test_health_and_catalog_contract():
    client = _make_client()
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["backend_mode"] == "SIMULATED"

    cat = client.get("/api/catalog")
    assert cat.status_code == 200
    data = cat.json()
    assert data["backend_mode"] == "SIMULATED"
    assert len(data["board_spec"]["bays"]) == 8
    assert data["board_spec"]["num_analog_buses"] == 12
    assert data["board_spec"]["total_crosspoint_switches"] == 596
    assert data["board_spec"]["ch446q_ic_count"] == 6
    assert len(data["tiles"]) == 13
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

    with client.websocket_connect("/ws/events") as ws:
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
