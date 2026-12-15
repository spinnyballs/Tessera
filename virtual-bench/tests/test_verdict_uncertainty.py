"""Verdict uncertainty and the decision rule (ADR-005, ``virtual_bench/uncertainty.py``).

The bands stay 2 % / 10 % (Roshan, 2026-12-13); what is tested here is that a verdict now says
how sure it is: PASS only when ``|Δ| + U`` is inside 2 %, FAIL only when ``|Δ| - U`` is past 10 %,
INCONCLUSIVE (with the verdicts either side) when the interval straddles an edge, and that the
uncertainty Studio estimates without extra runs covers what the board does at its switch corners.
"""

from __future__ import annotations

import math

import pytest

from virtual_bench.subcct_eval import PASS_PCT, WARN_PCT, corner_calibrations, verdict
from virtual_bench.uncertainty import (
    K_COVERAGE,
    LINEAR_ALLOWANCE,
    SWITCH_CORNERS,
    combine,
    decide,
    deck_reltol,
    decision_rule,
    row_budget,
    switch_spread,
    verdict_text,
)


def _has_ngspice() -> bool:
    from virtual_bench.spice_sim import _ensure_ngspice

    try:
        _ensure_ngspice()
        return True
    except RuntimeError:
        return False


needs_ngspice = pytest.mark.skipif(not _has_ngspice(), reason="ngspice not found (NGSPICE_BIN, ngspice_con, ngspice)")


# ----------------------------------------------------------------------------- the decision rule


def test_bands_stay_at_two_and_ten_percent():
    """Roshan's decision (2026-12-13): uncertainty does not widen the bands."""
    assert (PASS_PCT, WARN_PCT) == (2.0, 10.0)
    rule = decision_rule(PASS_PCT, WARN_PCT)
    assert rule["k"] == K_COVERAGE == 2.0
    assert "|Δ| + U ≤ 2 %" in rule["text"] and "|Δ| − U > 10 %" in rule["text"]


@pytest.mark.parametrize("d", [0.0, 1.0, -1.99, 2.0, -2.0, 2.01, 5.0, -9.99, 10.0, 10.01, -50.0])
def test_no_uncertainty_is_the_bare_band(d):
    assert decide(d, 0.0, PASS_PCT, WARN_PCT) == (verdict(d), None)
    assert decide(d, None, PASS_PCT, WARN_PCT) == (verdict(d), None)


@pytest.mark.parametrize("d,u,want", [
    (1.0, 0.5, ("PASS", None)),            # 1.5 inside 2
    (1.5, 0.5, ("PASS", None)),            # 2.0 exactly: inside (the band edge is inclusive)
    (1.6, 0.5, ("INCONCLUSIVE", ["PASS", "WARN"])),
    (-1.8, 0.5, ("INCONCLUSIVE", ["PASS", "WARN"])),  # the sign does not matter
    (2.2, 0.5, ("INCONCLUSIVE", ["PASS", "WARN"])),   # nominal WARN, could be PASS
    (2.6, 0.5, ("WARN", None)),
    (9.6, 0.5, ("INCONCLUSIVE", ["WARN", "FAIL"])),
    (10.4, 0.5, ("INCONCLUSIVE", ["WARN", "FAIL"])),  # nominal FAIL, could be WARN
    (10.6, 0.5, ("FAIL", None)),
    (5.0, 20.0, ("INCONCLUSIVE", ["PASS", "FAIL"])),  # straddles both edges
])
def test_guard_band_is_u_on_both_edges(d, u, want):
    assert decide(d, u, PASS_PCT, WARN_PCT) == want


@pytest.mark.parametrize("d", [None, float("nan"), float("inf")])
def test_no_delta_is_not_applicable(d):
    assert decide(d, 1.0, PASS_PCT, WARN_PCT) == ("N/A", None)


def test_overall_verdict_carries_the_range():
    inc = ("INCONCLUSIVE", ["PASS", "WARN"])
    assert combine([("PASS", None), inc]) == inc
    assert combine([("WARN", None), inc]) == ("WARN", None)  # a WARN is at least as bad as could-be-WARN
    assert combine([inc, ("INCONCLUSIVE", ["WARN", "FAIL"])]) == ("INCONCLUSIVE", ["WARN", "FAIL"])
    assert combine([("FAIL", None), inc]) == ("FAIL", None)
    assert combine([("N/A", None), ("PASS", None)]) == ("PASS", None)
    assert combine([("N/A", None)]) == ("N/A", None)
    assert combine([]) == ("N/A", None)
    assert verdict_text("INCONCLUSIVE", ["PASS", "WARN"]) == "INCONCLUSIVE (PASS–WARN)"
    assert verdict_text("PASS") == "PASS"


# ----------------------------------------------------------------------------- the budget


def test_switch_spread_uses_the_datasheet_corners():
    ch = switch_spread(["POGO_CONTACT", "CH446Q_PASS"])
    assert ch["switch"] == "CH446Q_PASS"
    assert ch["frac"] == pytest.approx(20 / 65)  # 65 Ω model, 45 typ .. 80 hot
    adg = switch_spread(["ADG1414_HV", "CH446Q_PASS"])
    assert adg["switch"] == "ADG1414_HV" and adg["frac"] == pytest.approx(4.5 / 9.5)  # modelled at its typical
    assert switch_spread(["POGO_CONTACT", "POWER_RELAY"]) is None  # milliohms, no corner data
    cal = switch_spread(["CH446Q_PASS"], calibrated=True)
    assert cal["frac"] == pytest.approx(80 / 65 - 1)  # measured: only the 25 -> 85 °C drift is left


def test_corner_calibrations_put_every_switch_at_its_corner():
    cals = corner_calibrations("tessera-24")
    assert set(cals) == {"typ", "hot"}
    for m, c in SWITCH_CORNERS.items():
        assert cals["typ"].switch_r_on[m] == c.low and cals["hot"].switch_r_on[m] == c.high
    assert not cals["hot"].is_datasheet and not cals["hot"].has_lane_data  # same routes, other R


def test_reltol_comes_from_the_loosest_deck():
    assert deck_reltol("R1 a b 1k\n.tran 1u 1m\n") == pytest.approx(1e-3)  # ngspice's default
    assert deck_reltol(".options reltol=2e-3 abstol=1n", ".option RELTOL = 5e-4") == pytest.approx(2e-3)
    assert deck_reltol(".options method=gear reltol=5m") == pytest.approx(5e-3)


def test_budget_terms():
    spread = {"frac": 0.3, "switch": "CH446Q_PASS", "basis": "test"}
    b = row_budget(3.0, board=True, iso_delta_pct=1.0, has_isolated=True, spread=spread, reltol=1e-3)
    comps = {c["source"]: c for c in b["components"]}
    assert comps["cut"]["half_width_pct"] == pytest.approx(1.0)
    # scales what the board adds, with the allowance for parts of it that do not move with R
    assert comps["switch_r"]["half_width_pct"] == pytest.approx((3.0 - 1.0) * 0.3 * LINEAR_ALLOWANCE)
    assert comps["solver"]["u_pct"] == pytest.approx(math.sqrt(2) * 0.1 / math.sqrt(3))
    u_c = math.sqrt(sum(c["u_pct"] ** 2 for c in b["components"]))
    assert b["u_c_pct"] == pytest.approx(u_c) and b["U_pct"] == pytest.approx(2 * u_c)
    assert "missing" not in b


def test_simulated_corners_replace_the_linear_estimate():
    spread = {"frac": 0.3, "switch": "CH446Q_PASS", "basis": "test"}
    b = row_budget(-2.0, board=True, iso_delta_pct=0.0, has_isolated=True, spread=spread,
                   corner_deltas={"typ": -1.6, "hot": -2.5})
    sw = next(c for c in b["components"] if c["source"] == "switch_r")
    assert sw["half_width_pct"] == pytest.approx(0.5)  # the larger move
    assert sw["estimate_half_width_pct"] == pytest.approx(0.6 * LINEAR_ALLOWANCE)  # what the estimate would have said


def test_spike_beyond_the_board_model_is_uncertainty_unless_the_band_removes_it():
    spike = {"run": "board", "full_band": 0.064, "at_limit": 0.047, "limit_hz": 20e6}
    b = row_budget(30.0, board=True, iso_delta_pct=0.5, has_isolated=True, spike=spike, whole=0.050)
    sp = next(c for c in b["components"] if c["source"] == "spike")
    assert sp["half_width_pct"] == pytest.approx(34.0)
    assert decide(30.0, b["U_pct"], PASS_PCT, WARN_PCT)[0] == "INCONCLUSIVE"
    gone = row_budget(30.0, board=True, iso_delta_pct=0.5, has_isolated=True, spike=spike, spike_removed=True, whole=0.05)
    assert "spike" not in {c["source"] for c in gone["components"]}


def test_what_cannot_be_estimated_is_named():
    b = row_budget(1.0, board=True)  # board run only: nothing to tell how good the cut is
    assert b["missing"] == ["cut"]
    assert "missing" not in row_budget(1.0, board=True, cut=False)  # recombined: nothing was cut
    assert row_budget(None, board=True) is None


# ----------------------------------------------------------------------------- on real circuits


@needs_ngspice
def test_rc_lowpass_near_the_pass_edge_is_inconclusive():
    """1 kHz RC low-pass on tessera-24: the board's 10 k path sits right at the 2 % edge."""
    from golden_circuits import BY_NAME, _setup
    from virtual_bench.subcct_eval import evaluate_partition

    dmap, spec, part = _setup(BY_NAME["rc_lowpass_10k"], "tessera-24")
    ev = evaluate_partition(dmap, spec, part)
    assert ev["decision_rule"]["k"] == 2.0 and ev["corners"] is False
    sc = ev["subccts"][0]
    assert sc["uncertainty"]["switch"]["switch"] == "CH446Q_PASS"
    rows = {r["label"]: r for r in sc["rows"]}
    out = rows["out_pp"]
    assert 2.0 < abs(out["delta_pct"]) < 2.0 + out["uncertainty"]["U_pct"]
    assert out["nominal_verdict"] == "WARN"
    assert (out["verdict"], out["verdict_range"]) == ("INCONCLUSIVE", ["PASS", "WARN"])
    assert rows["tdelay"]["verdict"] == "PASS"  # far from an edge: still a confident PASS
    assert (sc["verdict"], sc["verdict_range"]) == ("INCONCLUSIVE", ["PASS", "WARN"])
    assert (ev["verdict"], ev["verdict_range"]) == ("INCONCLUSIVE", ["PASS", "WARN"])


@needs_ngspice
@pytest.mark.parametrize("name,profile", [
    ("rc_lowpass", "rev1"),         # Δ not proportional to R: other board effects cancel part of it
    ("rc_highpass", "rev1"),        # a ratio of two rows that both move
    ("divider_loaded", "tessera-24"),
    ("pwm_rc_ripple_1k", "tessera-24"),
])
def test_estimate_covers_the_switch_corners(name, profile):
    """Run the board at 45 Ω and 80 Ω: the board Δ must stay inside the Δ ± U Studio gives without them,
    so no verdict the rule calls confident reads differently at a switch corner."""
    sys_path_scripts()
    from golden_circuits import BY_NAME, _setup
    from uncertainty_report import check_rows
    from virtual_bench.subcct_eval import evaluate_partition

    dmap, spec, part = _setup(BY_NAME[name], profile)
    ev = evaluate_partition(dmap, spec, part, corners=True)
    assert ev["corners"] is True
    rows = [r for r in check_rows(ev) if r["covered"] is not None]
    assert rows, "no board row with corner results"
    assert all(r["covered"] for r in rows), [r for r in rows if not r["covered"]]
    assert not [r for r in rows if r["contradicted"]]


def sys_path_scripts() -> None:
    import sys
    from pathlib import Path

    p = str(Path(__file__).resolve().parents[1] / "scripts")
    if p not in sys.path:
        sys.path.insert(0, p)
