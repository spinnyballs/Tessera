"""Bench supply: CV/CC power-up model, soft start and expected-transient rules."""

from __future__ import annotations

import pytest

from virtual_bench.bench_api import VirtualBench
from virtual_bench.spec import build_board_spec
from virtual_bench.supply import (
    ExpectedTransient,
    OvercurrentEvent,
    SupplySettings,
    evaluate_transients,
    simulate_power_up,
)

CAPS = {"P0": 60.0, "P2": 60.0}
OCP = {"P0": 3.0, "P2": 3.0}


def _events(res):
    return res.pop("_events")


def test_hard_power_up_hits_current_limit():
    s = SupplySettings(current_limit_a=5.0, soft_start=False, hard_ramp_ms=0.5, steady_load_a=0.1)
    res = simulate_power_up(s, 24.0, CAPS, OCP)
    ev = _events(res)
    # 120 uF x 24 V / 0.5 ms = 5.76 A (+ load) > 5 A: CC until the caps catch up
    assert res["peak_a"] == pytest.approx(5.0)
    assert res["peak_demand_a"] == pytest.approx(120e-6 * 24 / 0.5e-3 + 0.1, rel=0.01)
    assert 0.4 < res["cc_ms"] < 0.8
    assert [e.target for e in ev] == ["SUPPLY"]
    assert res["t_95pct_ms"] == pytest.approx(0.55, abs=0.05)


def test_soft_start_keeps_peak_under_limit():
    s = SupplySettings(current_limit_a=5.0, soft_start=True, ramp_ms=5.0, steady_load_a=0.1)
    res = simulate_power_up(s, 24.0, CAPS, OCP)
    assert _events(res) == []
    assert res["cc_ms"] == 0
    assert res["peak_a"] == pytest.approx(120e-6 * 24 / 5e-3 + 0.1, rel=0.02)


def test_bay_efuse_event_when_share_exceeds_bay_limit():
    s = SupplySettings(current_limit_a=10.0, soft_start=False, hard_ramp_ms=0.5, steady_load_a=0.0)
    res = simulate_power_up(s, 24.0, CAPS, {"P0": 2.0, "P2": 3.0})
    ev = _events(res)
    assert {e.target for e in ev} == {"P0"}  # 2.88 A per bay: over P0's 2 A, under P2's 3 A


def test_expected_transient_window_and_duration():
    ev = OvercurrentEvent("SUPPLY", 0.0, 0.6, 5.9, 5.0)
    rule = ExpectedTransient("inrush", "SUPPLY", max_cc_ms=1.0, window_start_ms=0.0, window_end_ms=5.0)
    warn, err = evaluate_transients([ev], [rule])
    assert [w["code"] for w in warn] == ["EXPECTED_TRANSIENT"] and err == []

    too_long = ExpectedTransient("inrush", "SUPPLY", max_cc_ms=0.5, window_end_ms=5.0)
    warn, err = evaluate_transients([ev], [too_long])
    assert warn == [] and [e["code"] for e in err] == ["SUPPLY_OCP_TRIP"]
    assert "exceeds expected transient" in err[0]["message"]

    late = OvercurrentEvent("SUPPLY", 6.0, 6.2, 5.9, 5.0)
    warn, err = evaluate_transients([late], [rule])
    assert warn == [] and len(err) == 1

    warn, err = evaluate_transients([ev], [])
    assert "no expected-transient rule" in err[0]["message"]


def test_expected_transient_on_a_net_covers_its_bays():
    ev = OvercurrentEvent("P4", 1.0, 1.5, 1.2, 0.5)
    rule = ExpectedTransient("fan stall", "FAN2_LOAD", max_cc_ms=1.0, window_end_ms=10.0)
    warn, err = evaluate_transients([ev], [rule], net_bays={"FAN2_LOAD": ["P4"]})
    assert len(warn) == 1 and err == []
    warn, err = evaluate_transients([ev], [rule], net_bays={"FAN2_LOAD": ["P5"]})
    assert warn == [] and [e["code"] for e in err] == ["EFUSE_TRIP"]


@pytest.mark.parametrize(
    "patch",
    [
        {"ramp_ms": 0.5},
        {"ramp_ms": 25.0},
        {"current_limit_a": 0.0},
        {"current_limit_a": float("nan")},
        {"expected_transients": [{"name": "x", "max_cc_ms": 5, "window_start_ms": 0, "window_end_ms": 2}]},
        {"expected_transients": [{"name": "x"}, {"name": "x"}]},
    ],
)
def test_supply_settings_validation(patch):
    with pytest.raises(ValueError):
        SupplySettings.from_dict(patch)


def test_bench_energize_uses_supply_and_interlocks():
    bench = VirtualBench(build_board_spec("rev1"))
    bench.place_tile("P0", "TPS5430_BUCK")
    bench.set_rail("P0", "VIN_PWR", 24.0)
    bench.set_supply({"current_limit_a": 1.0, "soft_start": False})
    res = bench.energize()
    assert res["energized"] is False and res["supply_trip"] is True  # 60 uF in 0.5 ms = 2.9 A > 1 A

    bench.set_supply({"soft_start": True, "ramp_ms": 5.0})
    res = bench.energize()
    assert res["energized"] is True and res["power_up"]["peak_a"] < 1.0
    with pytest.raises(RuntimeError, match="interlock"):
        bench.set_supply({"current_limit_a": 2.0})
    bench.de_energize()

    # No VIN_PWR load: the supply model is skipped entirely.
    bench.clear_board()
    bench.place_tile("A0", "OPA172_OPAMP")
    bench.set_rail("A0", "VPOS", 5.0)
    res = bench.energize()
    assert res["energized"] is True and res["power_up"] is None
