"""Ripple reproducers and stress tests (docs/audit/2026-12/ripple-stress.md).

The golden benchmark checks known answers. This file checks how easily an answer moves:

1. ripple reproducers: the mechanisms behind the dual-fan 12 V ripple readings, each in a deck
   that runs in a second or two;
2. solver options: the same deck under the settings a user is likely to try;
3. ngspice versions: only when ``TESSERA_NGSPICE_ALT`` points at a second ngspice;
4. edge-case inputs: wrong or extreme decks must get an answer or a clean refusal;
5. scale: generated designs with many parts and many Sub-CCTs;
6. long runs: cancel and parallel runs.

Fragile behaviour is ``xfail(strict=True)`` with its finding ID (RS-n), like the golden suite's
known gaps: a fix makes the test XPASS and fail, so the expectation has to move with the fix.
The default run adds about 25 s; ``--run-slow`` adds the converters and the large designs.
"""

from __future__ import annotations

import math
import os
import threading
import time

import pytest

from golden_circuits import BY_NAME, _pwm_rc, pct
from stress_harness import (
    EDGE_DECKS, SOLVERS, STRESS_DIR, alt_ngspice, divider_bank, follower_chain, gain_chain, import_report,
    inverter_chain, many_meas, measure, ngspice_version, run_text, spread_pct, staged, use_ngspice,
)
from test_golden_circuits import needs_ngspice
from virtual_bench.deck_runner import DeckCancelled, DeckRejected, DeckRunError, run_deck


def known(finding: str, why: str):
    return pytest.mark.xfail(strict=True, reason=f"{finding}: {why}")


# ============================================================================ 1. ripple reproducers

#: the spike height once the solver resolves it (reltol <= 5e-4, any max step, ngspice 42 to 47)
FAN_IPK_CONVERGED = 0.536


@needs_ngspice
def test_fan_turn_on_spike_converges_with_a_tight_reltol():
    """The model's answer: 0.536 A, the same on every ngspice version we tried."""
    got = measure("fan_pwm_spike", options="reltol=1e-4 abstol=1n vntol=10u chgtol=1e-14 itl4=40 method=gear")
    assert got["ipk_late"] == pytest.approx(FAN_IPK_CONVERGED, rel=0.03)
    assert got["v12pp"] == pytest.approx(0.070, rel=0.05)


@needs_ngspice
def test_fan_turn_on_spike_is_resolved_with_the_dual_fan_options():
    """RS-1 as the demo is written now (PR 120 gave the PWM ramp an explicit width): the deck's own
    options, reltol=2e-3 with gear and a 100 ns max step, land within 2 % of the converged value."""
    got = measure("fan_pwm_spike")
    assert got["ipk_late"] == pytest.approx(FAN_IPK_CONVERGED, rel=0.03)


@needs_ngspice
@known("RS-1", "with the ramp written as a zero-width PULSE (the demo until PR 120) the ns-wide spike is "
               "under-resolved at the dual-fan options: 0.08 A on ngspice <= 45, 0.41 A on >= 46, 0.536 A converged")
def test_fan_turn_on_spike_is_resolved_when_the_ramp_has_zero_width():
    got = measure("fan_pwm_spike_pw0")
    assert got["ipk_late"] == pytest.approx(FAN_IPK_CONVERGED, rel=0.10)


@needs_ngspice
@pytest.mark.slow
def test_chopped_load_behind_path_resistance_adds_i_times_r():
    """A 0.2 A chopped load 42 mOhm from the output capacitors adds 0.2 A x 42 mOhm to the ripple
    measured at the load. That is board physics and does not depend on the ngspice version."""
    ideal = measure(STRESS_DIR / "buck12_pwm_load.cir")
    board = measure(STRESS_DIR / "buck12_pwm_load_board.cir")
    assert board["v12_pp"] - ideal["v12_pp"] == pytest.approx(0.2 * 0.042, abs=1.5e-3)
    assert board["vcap_pp"] == pytest.approx(ideal["v12_pp"], rel=0.03)  # at the capacitors nothing changed


@needs_ngspice
@pytest.mark.parametrize("r_path", [0.042, 0.5])
def test_pulsed_load_formula_with_path_resistance(r_path):
    """Known answer for the same effect without a converter: ripple at the load = I ESR + droop + I R_path."""
    text = BY_NAME["pulsed_load_bank"].path.read_text(encoding="utf-8")
    text = text.replace("ILOAD rail 0", f"RPATH rail load {r_path}\nILOAD load 0").replace("PP v(rail)", "PP v(load)")
    got = run_text("pulsed_load_path.cir", text)["measurements"]["ripple_pp"]
    hand = 0.2 * 0.12 + 0.2 * 0.4 * 0.6 * 40e-6 / 220e-6 + 0.2 * r_path
    assert got == pytest.approx(hand, rel=0.005)


@needs_ngspice
@pytest.mark.parametrize("r_switch", [65, 130, 173])
def test_filter_cap_behind_switch_resistance_gains_esr_ripple(r_switch):
    """A filter capacitor wired through crosspoints has their resistance as ESR. Each PWM edge then
    steps the output by V r/(R + r) on top of the RC triangle: 79 mV becomes 100 to 133 mV for a
    10 k / 100 nF filter. This is the +64 % Studio reports for pwm_rc_ripple on every board (RS-3)."""
    text = BY_NAME["pwm_rc_ripple"].path.read_text(encoding="utf-8")
    text = text.replace("C1   out 0 100n", f"C1   out cx 100n\nRSW  cx 0 {r_switch}")
    got = run_text("pwm_rc_esr.cir", text)["measurements"]["ripple_pp"]
    hand = _pwm_rc(3.3, 0.4, 100e-6, (10e3 + r_switch) * 100e-9)["ripple_pp"] + 3.3 * r_switch / (10e3 + r_switch)
    assert got == pytest.approx(hand, rel=0.015)


# ============================================================================ 2. solver options

#: (deck, metric, allowed spread % over SOLVERS). Linear or well-conditioned decks: the answer
#: must not depend on the integration method or a 100x range of reltol.
ROBUST = (
    ("pwm_rc_ripple", "ripple_pp", 0.5),
    ("pulsed_load_bank", "ripple_pp", 0.5),
    ("schmitt_trigger", "hyst", 1.0),
    ("opamp_slew", "slew_v_per_us", 1.0),
    ("ne555_astable", "freq", 1.0),
    ("diode_clipper", "vmax", 0.5),
)
ROBUST_SLOW = (
    ("buck_esr_ripple", "ripple_pp", 1.0),
    ("boost_openloop", "ripple_pp", 1.0),
)


def _sweep(deck: str, metric: str, solvers=tuple(SOLVERS)):
    return [measure(deck, options=SOLVERS[s]).get(metric) for s in solvers]


@needs_ngspice
@pytest.mark.parametrize("deck,metric,limit", [pytest.param(*r, id=f"{r[0]}-{r[1]}") for r in ROBUST] +
                         [pytest.param(*r, id=f"{r[0]}-{r[1]}", marks=pytest.mark.slow) for r in ROBUST_SLOW])
def test_answer_does_not_depend_on_solver_options(deck, metric, limit):
    vals = _sweep(deck, metric)
    assert None not in vals, dict(zip(SOLVERS, vals))
    assert spread_pct(vals) <= limit, dict(zip(SOLVERS, vals))


@needs_ngspice
@pytest.mark.slow
@known("RS-1", "the spike height still follows the solver settings: 0.29 to 0.62 A between reltol=1e-2, the "
               "default trapezoidal method and gear (0.536 A converged)")
def test_fan_spike_does_not_depend_on_solver_options():
    assert spread_pct(_sweep("fan_pwm_spike", "ipk_late")) <= 5.0


@needs_ngspice
@pytest.mark.slow
@known("RS-7", "the TPS5430 macro's pulse-skip pattern follows the solver: ripple moves by several % "
               "between gear and trapezoidal, reltol 2e-3 and 1e-4")
def test_tps5430_ripple_does_not_depend_on_solver_options():
    solvers = [s for s in SOLVERS if s != "tight"]  # "tight" stalls, see the next test
    assert spread_pct(_sweep("buck12_pwm_load", "v12_pp", solvers)) <= 2.0


@needs_ngspice
@pytest.mark.slow
@known("RS-7", "reltol=1e-4 on the default (trapezoidal) method stalls at 1.7 ms of simulated time; "
               "the same tolerance with method=gear finishes in 10 s")
def test_tps5430_buck_finishes_with_a_tight_reltol():
    got = measure(STRESS_DIR / "buck12_pwm_load.cir", options=SOLVERS["tight"], timeout_s=60)
    assert got["v12_pp"] is not None


# ============================================================================ 3. ngspice versions

_ALT = alt_ngspice()
needs_alt = pytest.mark.skipif(_ALT is None, reason="set TESSERA_NGSPICE_ALT=/path/to/another/ngspice to compare versions")

#: (deck, metric) known to differ between ngspice <= 45 and >= 46, with the finding
VERSION_GAPS = {
    ("fan_pwm_spike_pw0", "ipk_late"): "RS-1",  # the ramp as a zero-width PULSE: 0.08 A against 0.41 A
    ("fan_pwm_spike_pw0", "v12pp"): "RS-1",
    ("buck_ripple", "ripple_pp"): "RS-7",  # 15 %: the TPS5430 macro's pulse-skip pattern
}


def _version_params():
    from golden_circuits import GOLDEN

    for name, metrics, slow in ([(c.name, [m.name for m in c.metrics], c.slow) for c in GOLDEN] +
                                [("fan_pwm_spike", ["ipk_late", "iavg", "v12pp", "v12bw"], False),
                                 ("fan_pwm_spike_pw0", ["ipk_late", "iavg", "v12pp"], False),
                                 ("buck12_pwm_load", ["v12_avg", "v12_pp"], False),
                                 ("buck12_pwm_load_board", ["v12_avg", "v12_pp"], False)]):
        for m in metrics:
            marks = [pytest.mark.slow] if slow else []
            if (name, m) in VERSION_GAPS:
                marks.append(known(VERSION_GAPS[(name, m)], "differs between ngspice <= 45 and >= 46"))
            yield pytest.param(name, m, marks=marks, id=f"{name}-{m}")


_version_cache: dict = {}


def _both_versions(deck: str):
    if deck not in _version_cache:
        _version_cache[deck] = (measure(deck, timeout_s=900), measure(deck, ngspice=_ALT, timeout_s=900))
    return _version_cache[deck]


@needs_ngspice
@needs_alt
@pytest.mark.parametrize("deck,metric", list(_version_params()))
def test_two_ngspice_versions_agree(deck, metric):
    """Every golden and reproducer deck, as written, on the default ngspice and on TESSERA_NGSPICE_ALT.

    2 % is Studio's own PASS band: two versions further apart than that can flip a verdict.
    """
    a, b = _both_versions(deck)
    assert a.get(metric) is not None and b.get(metric) is not None
    assert abs(pct(b[metric], a[metric])) <= 2.0, (
        f"{deck}.{metric}: {a[metric]:.6g} on {ngspice_version()} vs {b[metric]:.6g} on {ngspice_version(_ALT)}")


def _major(exe=None):
    """Major version of an ngspice executable, or None when it cannot be read."""
    digits = "".join(ch if ch.isdigit() else " " for ch in ngspice_version(exe)).split()
    return int(digits[0]) if digits else None


@needs_ngspice
def test_pulse_with_zero_width_means_what_this_ngspice_version_says():
    """ngspice 46 changed PULSE with PW=0 from "stay high until the period ends" to a zero-width
    pulse (rise, then fall at once). Decks must spell PW out; this pins the behaviour per version so
    an ngspice bump that changes it again is noticed (root cause of RS-1)."""
    deck = ("* PULSE with PW=0\nV1 a 0 PULSE(0 1 0 90u 10u 0 100u)\nR1 a 0 1k\n.tran 1u 300u\n"
            ".meas tran mid FIND v(a) AT=95u\n.end\n")
    checked = 0
    for exe in (None, _ALT):
        major = _major(exe)
        if major is None or (exe is None and checked):
            continue
        with use_ngspice(exe):
            got = run_text("pw0.cir", deck)["measurements"]["mid"]
        assert got == pytest.approx(0.5 if major >= 46 else 1.0, abs=0.02), f"ngspice {major}"
        checked += 1
    if not checked:
        pytest.skip("could not read the ngspice version")


# ============================================================================ 4. edge-case inputs

#: decks where the import path itself raises instead of reporting (name -> finding, exception)
IMPORT_TRACEBACKS = {"deep_parens": ("RS-13", "RecursionError in map_design on 3000 nested parentheses")}
#: wrong decks the importer accepts without a word
IMPORT_SILENT = {
    "title_is_element": "the first element is swallowed as the title and silently dropped",
    "duplicate_ref": "two parts with one name import as if nothing were wrong",
    "negative_r": "a negative resistance is imported as is",
    "huge_value": "1e999 is imported as is",
    "nan_value": "'nan' is imported as is",
    "no_value": "a resistor without a value is imported as is",
    "m_is_milli": "1M (one milliohm) is not pointed out",
    "no_ground": "a deck with no node 0 is accepted and called feasible",
    "param_cycle": "a circular .param is not reported",
    "param_undefined": "an undefined parameter is not reported",
    "self_subckt": "a subcircuit that instantiates itself is not reported",
    "mutual_subckt": "mutually recursive subcircuits are not reported",
    "meas_duplicate_name": "two .meas with one name: the second silently wins or loses",
}


@pytest.mark.parametrize("edge", [
    pytest.param(e, id=e.name, marks=[known(*IMPORT_TRACEBACKS[e.name])] if e.name in IMPORT_TRACEBACKS else [])
    for e in EDGE_DECKS])
def test_edge_deck_imports_without_a_traceback(edge):
    """parse -> map -> partition answers within seconds; the only exception allowed is ValueError."""
    t0 = time.perf_counter()
    try:
        from virtual_bench.design_ir import parse_spice_design
        from virtual_bench.design_map import map_design
        from virtual_bench.partitioner import partition_design
        from virtual_bench.spec import build_board_spec

        import_report(edge.files)
        partition_design(map_design(parse_spice_design("m.cir", edge.files)), build_board_spec("rev1"))
    except ValueError:
        pass
    assert time.perf_counter() - t0 < 20


@pytest.mark.parametrize("edge", [
    pytest.param(e, id=e.name, marks=[known("RS-13", IMPORT_SILENT[e.name])] if e.name in IMPORT_SILENT else [])
    for e in EDGE_DECKS if e.import_says and e.name not in IMPORT_TRACEBACKS])
def test_importer_points_out_what_is_wrong(edge):
    said = import_report(edge.files)
    assert any(w in s for s in said for w in edge.import_says), f"{edge.what}: the import report says {said or 'nothing'}"


@needs_ngspice
@pytest.mark.parametrize("edge", [pytest.param(e, id=e.name) for e in EDGE_DECKS])
def test_edge_deck_runs_or_is_refused_cleanly(edge):
    """The runner returns a result or raises DeckRejected / DeckRunError, within the time limit."""
    t0 = time.perf_counter()
    try:
        res = run_deck("m.cir", edge.files, timeout_s=30)
    except (DeckRejected, DeckRunError) as e:
        assert str(e).strip(), "an empty error message"
        assert edge.run in ("error", "any"), f"{edge.what}: expected a result, got {type(e).__name__}: {e}"
    else:
        assert edge.run != "error", f"{edge.what}: expected a refusal, ran with {res['measurements']}"
        if isinstance(edge.run, float):
            assert res["measurements"]["vb"] == pytest.approx(edge.run, rel=1e-3)
    assert time.perf_counter() - t0 < 40


@needs_ngspice
@known("RS-14", "the missing-vector message names 'as' (a word of ngspice's log), not the node 'nosuch'")
def test_missing_measure_node_is_named_in_the_error():
    from stress_harness import EDGE_BY_NAME

    with pytest.raises(DeckRunError) as e:
        run_deck("m.cir", EDGE_BY_NAME["meas_missing_node"].files)
    assert "nosuch" in str(e.value).splitlines()[0]


@needs_ngspice
@known("RS-14", "include files that include each other crash ngspice (signal 11); the message blames the memory limit")
def test_include_cycle_is_refused_before_ngspice_runs():
    from stress_harness import EDGE_BY_NAME

    with pytest.raises(DeckRejected):
        run_deck("m.cir", EDGE_BY_NAME["include_cycle"].files)


@needs_ngspice
@pytest.mark.slow
@known("RS-14", "one unterminated 1 ns transmission line makes a 1 ms run take over 20 s "
                "(ngspice steps at the line delay while the reflections ring)")
def test_short_transmission_line_does_not_stall_a_run():
    deck = ("* tline\nV1 a 0 DC 1\nT1 a 0 b 0 Z0=50 TD=1n\nR2 b 0 1k\n.tran 1u 1m\n"
            ".meas tran vb AVG v(b) FROM=0.5m TO=1m\n.end\n")
    assert run_text("tline.cir", deck, timeout_s=10)["measurements"]["vb"] == pytest.approx(1.0, rel=0.01)


# ============================================================================ 5. scale


@needs_ngspice
def test_five_hundred_measurements_run():
    res = run_text("many_meas.cir", many_meas(500))
    assert sum(v is not None for v in res["measurements"].values()) == 500


def test_follower_chain_splits_into_many_subccts_quickly():
    """32 op-amp loops on Rev-1: 16 Sub-CCTs, well under a second."""
    _dmap, _spec, part, t = staged(follower_chain(32), "rev1")
    assert part.feasible and len(part.subccts) >= 12
    assert t["partition"] < 10


def _fit_checks(n: int) -> int:
    from virtual_bench import partitioner

    calls = [0]
    real = partitioner.place_parts

    def counting(*a, **kw):
        calls[0] += 1
        return real(*a, **kw)

    partitioner.place_parts = counting
    try:
        staged(divider_bank(n), "rev1")
    finally:
        partitioner.place_parts = real
    return calls[0]


@known("RS-10", "placement trials grow with the square of the part count (265 for 20 dividers, 1030 for 40) "
                "and time with about its cube: 200 dividers take 38 s, 400 take minutes")
def test_partition_work_grows_about_linearly_with_design_size():
    assert _fit_checks(40) <= 2.5 * _fit_checks(20)


@pytest.mark.slow
def test_two_hundred_part_design_partitions_within_a_minute():
    """Today's ceiling, so a regression is noticed: 100 dividers (201 parts) take about 4 s."""
    _dmap, _spec, part, t = staged(divider_bank(100), "rev1")
    assert part.feasible and t["partition"] < 60


@known("RS-11", "resistors make the stages one strongly connected unit: the chain is reported as a single "
                "'feedback loop' that fits no board, although every op-amp output is a clean cut")
def test_chain_of_inverting_stages_can_be_split():
    _dmap, _spec, part, _t = staged(inverter_chain(8), "tessera-24-modular")
    assert part.feasible, [i.message for i in part.issues][:2]


@known("RS-12", "the dividers fit Rev-1 in pairs, but on the 24-bay board more of them share a Sub-CCT and the "
                "source net fails CROSSPOINT_OVERCURRENT; the partitioner does not split further to cure an ERC error")
def test_a_bigger_board_does_not_make_a_design_infeasible():
    assert staged(divider_bank(10), "rev1")[2].feasible
    part = staged(divider_bank(10), "tessera-24-modular")[2]
    assert part.feasible, [i.message for i in part.issues][:2]


# ---- many Sub-CCTs in series: what the per-Sub-CCT audit shows against what the whole board does


@pytest.fixture(scope="module")
def chain8():
    from virtual_bench.recombine import recombine
    from virtual_bench.subcct_eval import evaluate_partition

    dmap, spec, part, _t = staged(gain_chain(8), "rev1")
    return part, evaluate_partition(dmap, spec, part), recombine(dmap, spec, part)


@needs_ngspice
def test_gain_chain_compounds_what_each_subcct_passes(chain8):
    """Eight gain-of-one stages on Rev-1 (7 Sub-CCTs). Every hand-on waveform is within 0.6 % and
    PASSes; the recombined board is 8.7 % low. The numbers are pinned so a model change shows."""
    part, ev, rc = chain8
    assert len(part.subccts) >= 6
    waves = [abs(r["delta_pct"]) for sc in ev["subccts"] for r in sc["rows"]
             if r["kind"] != "meas" and r.get("delta_pct") is not None and "waveform" in r["label"]]
    assert waves and max(waves) < 2.0
    gain = next(r["recombined"] for r in rc["rows"] if r["label"] == "gain")
    assert gain == pytest.approx(0.913, abs=0.02)


@needs_ngspice
@known("RS-9", "the per-Sub-CCT audit has no row for accumulated error: all hand-on waveforms PASS while the "
               "recombined gain is 8.7 % off (G-5, now with numbers)")
def test_subcct_audit_warns_when_the_recombined_board_is_out_of_band(chain8):
    _part, ev, rc = chain8
    off = [r for r in rc["rows"] if r["verdict"] != "PASS"]
    audit_flags = [r for sc in ev["subccts"] for r in sc["rows"]
                   if r["verdict"] in ("WARN", "FAIL") and r.get("delta_pct") is not None]
    assert not off or audit_flags


@needs_ngspice
@known("RS-8", "a .meas PARAM built from values in two Sub-CCTs ('gain' = out_pp/in_pp) is a FAIL row in every "
               "Sub-CCT ('ran in the whole design, no value on the board'), so the whole evaluation reads FAIL")
def test_derived_measurement_across_subccts_is_not_a_fail_in_each(chain8):
    _part, ev, _rc = chain8
    rows = [r for sc in ev["subccts"] for r in sc["rows"] if r["label"] == "gain"]
    assert rows and not [r for r in rows if r["verdict"] == "FAIL"]


# ============================================================================ 6. long runs


@needs_ngspice
def test_cancel_stops_an_evaluation_between_and_inside_runs():
    """31 ngspice runs queued (15 Sub-CCTs); Cancel after one second ends the evaluation promptly."""
    from virtual_bench.subcct_eval import evaluate_partition

    dmap, spec, part, _t = staged(gain_chain(16), "rev1")
    flag = threading.Event()
    timer = threading.Timer(1.0, flag.set)
    timer.start()
    t0 = time.perf_counter()
    try:
        with pytest.raises(DeckCancelled):
            evaluate_partition(dmap, spec, part, cancel=flag)
    finally:
        timer.cancel()
    assert time.perf_counter() - t0 < 6.0


@needs_ngspice
def test_cancel_stops_a_run_that_would_take_hours():
    """One second of simulated time with a 10 ns step limit is 100 million steps; Cancel ends it at once."""
    deck = "* long\nV1 a 0 SIN(0 1 1k)\nR1 a b 1k\nC1 b 0 100n\n.tran 1m 1 0 10n\n.end\n"
    flag = threading.Event()
    timer = threading.Timer(1.0, flag.set)
    timer.start()
    t0 = time.perf_counter()
    try:
        with pytest.raises(DeckCancelled):
            run_text("long.cir", deck, timeout_s=120, cancel=flag)
    finally:
        timer.cancel()
    assert time.perf_counter() - t0 < 6.0


@needs_ngspice
@pytest.mark.skipif(os.name == "nt", reason="relies on the POSIX address-space limit the runner sets for ngspice")
def test_a_hundred_million_output_points_are_refused_at_once():
    """`.tran 10n 1` asks ngspice for 100 million output rows; it fails to allocate them and the
    runner reports a memory error within seconds instead of filling the disk."""
    deck = "* huge\nV1 a 0 SIN(0 1 1k)\nR1 a b 1k\nC1 b 0 100n\n.tran 10n 1 0 10n\n.end\n"
    t0 = time.perf_counter()
    with pytest.raises(DeckRunError, match="memory"):
        run_text("huge.cir", deck, timeout_s=60)
    assert time.perf_counter() - t0 < 20


@needs_ngspice
def test_parallel_runs_do_not_disturb_each_other():
    """Eight decks at once (different R values): each gets its own answer."""
    out: dict = {}

    def one(k: int) -> None:
        deck = f"* par {k}\nV1 a 0 DC 1\nR1 a b {k}k\nR2 b 0 1k\n.tran 1u 1m\n.meas tran vb AVG v(b) FROM=0.5m TO=1m\n.end\n"
        out[k] = run_text(f"par{k}.cir", deck)["measurements"]["vb"]

    threads = [threading.Thread(target=one, args=(k,)) for k in range(1, 9)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert out == {k: pytest.approx(1 / (k + 1), rel=1e-4) for k in range(1, 9)}
    assert not math.isnan(sum(out.values()))
