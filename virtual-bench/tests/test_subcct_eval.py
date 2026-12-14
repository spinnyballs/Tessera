"""Stage-5 import (ADR-002 §7, issue #47): boundary replay, downstream loads and the per-Sub-CCT Δ audit."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from virtual_bench.deck_runner import compress_pwl, run_deck
from virtual_bench.design_ir import parse_spice_design
from virtual_bench.design_map import map_design
from dual_fan_ref import overrides_for
from virtual_bench.partitioner import partition_design
from virtual_bench.spec import build_board_spec
from virtual_bench.spice_sim import _ensure_ngspice
from virtual_bench.subcct_deck import build_subcct_deck
from virtual_bench.subcct_eval import _model_current, build_whole_deck, coupled_rails, evaluate_partition, fit_load

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DUAL_FAN = Path(__file__).resolve().parents[2] / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"


# The two-stage fixture exercises cutting a design: with ADR-003 project tiles it fits on one Rev-1
# board, so these tests route its loops through the matrix (project tiles off) to keep the split.
_MATRIX_LOOPS = {"two_stage_buck.cir": False}

def _has_ngspice() -> bool:
    try:
        _ensure_ngspice()
        return True
    except RuntimeError:
        return False


needs_ngspice = pytest.mark.skipif(not _has_ngspice(), reason="ngspice not found (NGSPICE_BIN, ngspice_con, ngspice)")


def _setup(path: Path, profile: str):
    dmap = map_design(parse_spice_design(path.name, {path.name: path.read_text(encoding="utf-8")}), overrides=overrides_for(path))
    spec = build_board_spec(profile)
    return dmap, spec, partition_design(dmap, spec, loop_local=_MATRIX_LOOPS.get(path.name, True))


def test_compressed_pwl_stays_within_tolerance():
    t = np.linspace(0, 1e-3, 100_001)
    y = np.sin(2 * np.pi * 2e3 * t) + 0.5 * (np.mod(t, 4e-5) < 2e-5)  # sine plus a 25 kHz square
    xs, ys = compress_pwl(t, y, 1e-3)
    assert len(xs) < len(t) / 20
    assert xs[0] == t[0] and xs[-1] == t[-1] and np.all(np.diff(xs) > 0)
    assert np.max(np.abs(np.interp(t, xs, ys) - y)) < 1.2e-3
    # a point cap raises the tolerance instead of failing
    xs2, _ = compress_pwl(t, y, 1e-6, max_points=500)
    assert len(xs2) <= 500


def test_load_fit_recovers_a_series_rc_and_a_shunt():
    """1 kOhm + 10 nF to ground, in parallel with 50 kOhm, driven with two tones."""
    t = np.linspace(0, 2e-3, 40_001)
    v = 0.2 + 0.1 * np.sin(2 * np.pi * 2e3 * t) + 0.05 * np.sin(2 * np.pi * 40e3 * t)
    truth = {"G": 1 / 50e3, "C": 0.0, "Rs": 1e3, "Cs": 10e-9, "I0": 0.0}
    i = _model_current(t, v, truth)
    fit = fit_load(t, v, i)
    assert fit["nrmse"] < 0.02
    assert fit["Cs"] == pytest.approx(10e-9, rel=0.05)
    assert fit["Rs"] == pytest.approx(1e3, rel=0.05)
    assert 1 / fit["G"] == pytest.approx(50e3, rel=0.05)


def test_whole_deck_splits_cut_nets_with_ammeters():
    dmap, spec, part = _setup(FIXTURES / "two_stage_buck.cir", "rev1")
    whole = build_whole_deck(dmap, part)
    # s1 leaves S1 (the stage-1 op-amp) for RLP in S2: one ammeter, RLP moved to the far side
    assert whole.load_vecs == {(1, "s1"): ["i(vam_s1_o1_0)"]}
    assert "VAM_s1_o1_0 s1 s1__o1 0" in whole.text
    assert "RLP s1__o1 s1f 1k" in whole.text
    assert whole.drive_vec["s1"] == "v(s1)"
    assert {"v(s1)", "i(vam_s1_o1_0)"} <= set(whole.captures())


def test_rails_from_another_subcct_are_held_by_the_bench():
    """dual-fan S2 has the MCU and the level shifter but not the LDOs that make 3.3 V and 1.8 V."""
    dmap, spec, part = _setup(DUAL_FAN, "tessera-24")
    s1, s2 = part.subcct(1), part.subcct(2)
    rails2 = {s["net"]: s["source"] for s in build_subcct_deck(dmap, spec, s2, mode="ideal").sources if s["kind"] == "rail"}
    assert rails2 == {"v3v3": "DC 3.3", "v1v8": "DC 1.8"}
    assert not [s for s in build_subcct_deck(dmap, spec, s1, mode="ideal").sources if s["kind"] == "rail"]
    # the 24 V input and the LDO rails feed both halves, so evaluation replays them from the whole run
    assert set(coupled_rails(dmap, part)) == {"vin24", "v3v3", "v1v8"}
    replay = build_subcct_deck(dmap, spec, s2, mode="ideal", rails={"v3v3": "PWL(0 0 1m 3.3)"})
    assert "V_RAIL_v3v3 v3v3 0 PWL(0 0 1m 3.3)" in replay.text


@needs_ngspice
def test_ammeters_do_not_change_the_design():
    dmap, spec, part = _setup(FIXTURES / "two_stage_buck.cir", "rev1")
    orig = run_deck("o.cir", {"o.cir": (FIXTURES / "two_stage_buck.cir").read_text(encoding="utf-8")})["measurements"]
    whole = build_whole_deck(dmap, part)
    res = run_deck("w.cir", {"w.cir": whole.text}, capture=whole.captures())
    for k, v in orig.items():
        assert res["measurements"][k] == pytest.approx(v, rel=2e-3, abs=1e-6), k
    i = np.asarray(res["captures"]["i(vam_s1_o1_0)"]["y"])
    assert np.max(np.abs(i)) > 1e-6  # stage 2's RC low-pass draws current from s1


@needs_ngspice
def test_two_stage_subccts_match_the_whole_design():
    """Exit criterion of #47: replayed and loaded, each Sub-CCT matches the whole design."""
    dmap, spec, part = _setup(FIXTURES / "two_stage_buck.cir", "rev1")
    ev = evaluate_partition(dmap, spec, part)
    assert ev["format"] == "tessera.evaluation" and len(ev["subccts"]) == 2
    s1, s2 = ev["subccts"]
    # the cut itself: isolated runs within 1 % of the whole design
    for sc in (s1, s2):
        assert sc["runs"]["ideal"]["ok"] and sc["runs"]["matrix"]["ok"]
        for r in sc["rows"]:
            if r["iso_delta_pct"] is not None:
                assert abs(r["iso_delta_pct"]) < 1.0, (sc["name"], r)
    rows2 = {r["label"]: r for r in s2["rows"]}
    assert {"out_pp", "out_avg"} <= set(rows2)
    # the board costs a little, not a lot
    assert abs(rows2["out_pp"]["delta_pct"]) < 5.0
    assert ev["verdict"] in ("PASS", "WARN")
    load = next(p for p in s1["ports"] if p["net"] == "s1")["load"]
    assert load["model"] == "rc" and load["fit_nrmse"] < 0.1
    assert next(p for p in s2["ports"] if p["net"] == "s1")["replay"]["points"] > 10
    assert any(r["kind"] == "port" and r["label"] == "v(s1) waveform" for r in s1["rows"])
    # avdd is set by an ideal source in each half: nothing to replay
    assert not [p for sc in (s1, s2) for p in sc["ports"] if p["kind"] == "rail"]


@needs_ngspice
def test_sensor_mcu_replays_simulation_only_data():
    dmap, spec, part = _setup(FIXTURES / "sensor_mcu_adc.cir", "rev1")
    ev = evaluate_partition(dmap, spec, part, modes=("ideal",))
    s2 = next(s for s in ev["subccts"] if s["index"] == 2)
    codes = [p for p in s2["ports"] if p["kind"] == "virtual" and p["direction"] == "drive"]
    assert codes and all(isinstance(p["replay"], dict) for p in codes)
    assert any("SIM-ONLY" in n for n in s2["notes"])
    duty = next(r for r in s2["rows"] if r["label"] == "duty_s2")
    assert abs(duty["iso_delta_pct"]) < 3.0
    assert "matrix" not in s2["runs"]


@needs_ngspice
def test_evaluation_reports_progress_and_can_be_cancelled():
    """Issue #67: one progress call per ngspice run, and a cancel stops the whole job."""
    import threading

    from virtual_bench.deck_runner import DeckCancelled

    dmap, spec, part = _setup(FIXTURES / "two_stage_buck.cir", "rev1")
    fits = sum(1 for sc in part.subccts if sc.fits)
    calls = []
    evaluate_partition(dmap, spec, part, analyses=[".tran 1u 1m"], progress=lambda *a: calls.append(a))
    total = 1 + 2 * fits
    assert [c[1] for c in calls] == list(range(total + 1))
    assert all(c[2] == total for c in calls)
    assert calls[0][0] == "whole design" and calls[-1][0] == "done"

    flag = threading.Event()
    seen = []

    def progress(label, done, total):
        seen.append(label)
        if done == 1:  # whole design finished: cancel during the first Sub-CCT run
            flag.set()

    with pytest.raises(DeckCancelled):
        evaluate_partition(dmap, spec, part, analyses=[".tran 1u 1m"], progress=progress, cancel=flag)
    assert len(seen) == 2  # never started a third run
