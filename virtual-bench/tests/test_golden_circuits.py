"""Golden-reference benchmark (docs/audit/2026-12/golden-circuits.md).

Circuits with hand-calculable answers, checked three ways: hand vs plain ngspice, and hand vs
the full Studio path (import, partition, evaluate with switch models, recombine on the board).

* ``test_ngspice_matches_hand``: every deck, fast (a few seconds), runs in CI.
* ``test_studio_board_matches_hand``: Rev-1 for the quick circuits by default; every profile and
  the switching converters with ``--run-slow`` (about 17 minutes).
* Known gaps are ``xfail(strict=True)`` with the finding ID from the write-up, so fixing one
  makes its test XPASS and fail: then move the limit, not the circuit.
"""

from __future__ import annotations

import functools

import pytest

from golden_circuits import BY_NAME, GOLDEN, PROFILES, pct, run_ngspice, run_studio
from virtual_bench.spice_sim import _ensure_ngspice


def _has_ngspice() -> bool:
    try:
        _ensure_ngspice()
        return True
    except RuntimeError:
        return False


needs_ngspice = pytest.mark.skipif(not _has_ngspice(), reason="ngspice not found (NGSPICE_BIN, ngspice_con, ngspice)")

#: Studio's own PASS band (subcct_eval.PASS_PCT). The board may differ from the hand value by this
#: much on top of the metric's own hand-vs-ngspice allowance.
BOARD_TOL_PCT = 2.0

_ALL = set(PROFILES)

#: (circuit, metric) -> (finding ID, profiles it applies to, why). See the write-up for each.
KNOWN_BOARD_GAPS = {
    ("rc_lowpass", "gain"): ("G-4", _ALL, "260 ohm of switch path in a 1 k RC: -11 %"),
    ("rc_highpass", "phase_deg"): ("G-4", _ALL, "switch path in series with the 1 k shunt: phase 37.5 deg, not 45"),
    ("rlc_series", "gain_r"): ("G-4", _ALL, "~170 ohm of path in a 31.6 ohm series loop"),
    ("rlc_series", "q"): ("G-4", _ALL, "Q 10 -> 1.56 from path resistance"),
    ("opamp_inverting", "gain"): ("G-4", _ALL, "Rin sits outside the project-tile loop: 1 k + 130 ohm"),
    ("opamp_inverting", "gain_at_bw"): ("G-4", _ALL, "summing-node switch R and C"),
    ("sallen_key_lp", "gain"): ("G-4", _ALL, "R/C network outside the buffer loop: -3.8 %"),
    ("filter_chain", "gain_f0"): ("G-4", _ALL, "two Sallen-Key stages through the matrix: -8 to -9 %"),
    ("filter_chain", "s2_pp"): ("G-4", _ALL, "same, at the 4th-order output"),
    # G-9 (a one-transistor stage did not fit Rev-1) closed by the staged import: a transistor with no
    # tile is SKIPPED, which takes no bay, so the stage fits.
    ("bjt_ce_bias", "gain"): ("G-4", _ALL, "emitter bypass cap behind 130 ohm of switches: gain -10, not -35"),
    ("buck_ripple", "il_pp"): ("G-7", _ALL, "TPS5430 macro pulse-skips: IL ripple ~1.9 A pp, 2.3x the PWM value"),
    ("buck_ripple", "ripple_pp"): ("G-7", _ALL, "TPS5430 macro pulse-skips: ~170 mV, not ~24 mV"),
    # ---- docs/audit/2026-12/ripple-stress.md
    ("pwm_rc_ripple", "ripple_pp"): ("RS-3", _ALL, "the filter cap returns through ~170 ohm of crosspoints: +64 %"),
    ("pwm_rc_ripple_1k", "ripple_pp"): ("RS-3", _ALL, "same at 1 k / 1 uF: 382 mV, not 79 mV"),
    # tessera-24 is not in the list: since the load resistors return on a GND pad (PR 122) it reads -2.93 %
    # against a 3 % limit. That is a near miss, not a fix of RS-6: the rise time depends on the route.
    ("opamp_slew", "t_rise"): ("RS-6", _ALL - {"tessera-24"},
                               "follower feedback through the matrix: small-signal rise -14 % to +14 %, by profile"),
}

#: Circuits the board must refuse (partition infeasible, ERC error), with the finding that made it so.
#: ``buck_openloop`` builds its converter from simulation-only switches, so its 5 ohm, 1 A load used to
#: be routed through CH446Q signal switches with a PASS (G-2, fixed): ERC now sees the low-ohm load.
BOARD_REFUSES = {
    "buck_openloop": ("G-2", "SWITCH_OVERCURRENT_RISK"),
    "buck_esr_ripple": ("G-2", "SWITCH_OVERCURRENT_RISK"),
}

#: Circuits the board should refuse but accepts today (strict xfail): move them to BOARD_REFUSES with
#: the ERC code once fixed. ``pulsed_load_bank`` puts a 20 V source and a 0.2 A current-source load
#: on CH446Q signal switches; its nets are rated at the nominal 3.3 V / 1 mA and ERC passes (RS-4).
BOARD_SHOULD_REFUSE = {
    "pulsed_load_bank": ("RS-4", "20 V and a 0.2 A current-source load on signal crosspoints pass ERC"),
}


@functools.lru_cache(maxsize=None)
def _ngspice(name: str):
    return run_ngspice(BY_NAME[name])


@functools.lru_cache(maxsize=None)
def _studio(name: str, profile: str):
    return run_studio(BY_NAME[name], profile, attribute=False)


def _ngspice_params():
    for c in GOLDEN:
        for m in c.metrics:
            marks = [pytest.mark.slow] if c.slow else []
            if m.ngspice_gap:
                marks.append(pytest.mark.xfail(strict=True, reason=f"model limit: {m.ngspice_gap}"))
            yield pytest.param(c.name, m.name, marks=marks, id=f"{c.name}-{m.name}")


@needs_ngspice
@pytest.mark.parametrize("circuit,metric", list(_ngspice_params()))
def test_ngspice_matches_hand(circuit, metric):
    c = BY_NAME[circuit]
    m = next(x for x in c.metrics if x.name == metric)
    got = _ngspice(circuit).get(metric)
    assert got is not None, f"{circuit}: .meas {metric} failed in ngspice"
    err = pct(got, m.hand)
    assert abs(err) <= m.tol_pct, f"{circuit}.{metric}: ngspice {got:.6g} vs hand {m.hand:.6g} ({err:+.3f} %, limit {m.tol_pct} %)"


#: Circuits whose Studio run takes over ~10 s per profile: slow even on Rev-1.
_HEAVY = {"opamp_inverting", "opamp_noninverting", "buck_openloop", "buck_ripple", "boost_openloop"}


def _board_params():
    for c in GOLDEN:
        for prof in PROFILES:
            for m in c.metrics:
                marks = []
                if c.slow or prof != "rev1" or c.name in _HEAVY:
                    marks.append(pytest.mark.slow)
                gap = KNOWN_BOARD_GAPS.get((c.name, m.name))
                if gap and prof in gap[1]:
                    marks.append(pytest.mark.xfail(strict=True, reason=f"{gap[0]}: {gap[2]}"))
                if c.name in BOARD_SHOULD_REFUSE:
                    marks.append(pytest.mark.xfail(strict=True, reason=": ".join(BOARD_SHOULD_REFUSE[c.name])))
                yield pytest.param(c.name, prof, m.name, marks=marks, id=f"{c.name}-{prof}-{m.name}")


@needs_ngspice
@pytest.mark.parametrize("circuit,profile,metric", list(_board_params()))
def test_studio_board_matches_hand(circuit, profile, metric):
    c = BY_NAME[circuit]
    m = next(x for x in c.metrics if x.name == metric)
    if circuit in BOARD_REFUSES or circuit in BOARD_SHOULD_REFUSE:
        from golden_circuits import _setup

        finding, code = BOARD_REFUSES.get(circuit) or BOARD_SHOULD_REFUSE[circuit]
        _, _, part = _setup(c, profile)
        assert not part.feasible, f"{finding}: {circuit} must not be accepted on {profile}"
        if circuit in BOARD_REFUSES:
            assert any(code in i.message for i in part.issues), [i.message for i in part.issues]
        return
    r = _studio(circuit, profile)
    assert r.error is None, r.error
    assert r.feasible, f"{circuit} does not fit {profile}: {r.issues}"
    # the cut itself must hold: each Sub-CCT run alone (ideal mode) matches the whole design
    for k, d in r.iso_delta.items():
        assert d < 1.0, f"{circuit} on {profile}: isolated Sub-CCT differs from the whole design on {k} by {d:.2f} %"
    got = r.board.get(metric)
    assert got is not None, f"{circuit} on {profile}: .meas {metric} did not survive recombination"
    err = pct(got, m.hand)
    limit = BOARD_TOL_PCT + m.tol_pct
    assert abs(err) <= limit, (
        f"{circuit}.{metric} on {profile}: board {got:.6g} vs hand {m.hand:.6g} ({err:+.2f} %, limit {limit} %)")


# ----------------------------------------------------------------------------- fixed bugs
# Each of these was a strict xfail in the audit (PR 98) and is fixed now; they guard the fix.


@pytest.mark.parametrize("profile", ["rev1", "tessera-24-modular", "tessera-24-a4"])
def test_instrument_oversubscription_is_reported(profile):
    """G-1: a third AWG source on a 2-AWG board is reported, and the evaluation notes say so."""
    from golden_circuits import _setup

    _, _, part = _setup(BY_NAME["ina_3opamp"], profile)
    issues = " ".join(i["message"] for i in part.to_dict()["issues"]).lower()
    assert not part.feasible or "awg" in issues
    links = [lk for sc in part.subccts for lk in (sc.placement.sim_links if sc.placement else [])]
    assert any("no free awg" in lk["reason"].lower() for lk in links), links


def test_instrument_fits_on_six_awg_board():
    from golden_circuits import _setup

    _, _, part = _setup(BY_NAME["ina_3opamp"], "tessera-24")
    assert "awg" not in " ".join(i.message for i in part.issues).lower()


def test_power_net_through_signal_switches_is_refused():
    """G-2: a 5 ohm (1 A) load must not be routed through CH446Q signal switches with an ERC PASS."""
    from golden_circuits import _setup

    _, _, part = _setup(BY_NAME["buck_openloop"], "rev1")
    sc = part.subccts[0]
    assert not part.feasible
    assert not sc.erc["passed"]
    assert any(e["code"] == "SWITCH_OVERCURRENT_RISK" for e in sc.erc["errors"]), sc.erc


def test_recombine_rewrites_current_measurements():
    """G-6: i(L1) must follow L1 into its Sub-CCT subcircuit."""
    from golden_circuits import _setup
    from virtual_bench.recombine import build_recombined_deck

    dmap, spec, part = _setup(BY_NAME["buck_openloop"], "tessera-24")
    rec = build_recombined_deck(dmap, spec, part)
    assert ".meas tran il_pp PP i(L1)" not in rec.text
    assert "i(l.x_s1.l1)" in rec.text
    assert "il_pp" in rec.meas


# ----------------------------------------------------------------------------- open gaps (ripple-stress.md)


@needs_ngspice
@pytest.mark.slow
@pytest.mark.xfail(strict=True, reason="RS-5: nothing of the boost converter is wired on the bench (switches simulation-only, "
                                       "inductor blank, C and load 'test fixture'), yet vout and ripple_pp read PASS with no note")
def test_a_design_with_nothing_on_the_board_is_not_a_plain_pass():
    from golden_circuits import _setup
    from virtual_bench.subcct_eval import evaluate_partition

    dmap, spec, part = _setup(BY_NAME["boost_openloop"], "rev1")
    assert not part.subccts[0].placement.nets  # no net is routed: the board run is the ideal run
    ev = evaluate_partition(dmap, spec, part)
    rows = [r for r in ev["subccts"][0]["rows"] if r["kind"] == "meas" and r["label"] in ("vout", "ripple_pp")]
    assert all(r["verdict"] != "PASS" or r.get("note") for r in rows), rows
