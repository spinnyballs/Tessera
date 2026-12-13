"""The Δ audit's ripple band filter (virtual_bench.band_filter): PP/RMS rows through a chosen band."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

from virtual_bench.band_filter import (BandRow, BandSettings, BandSpec, PRESETS, apply_band, band_rows, band_value,
                                      inspect_row, row_checks, spike_note)
from virtual_bench.deck_runner import run_deck

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_circuits import BY_NAME, _setup  # noqa: E402
from test_subcct_deck import needs_ngspice  # noqa: E402


def _sine(f: float, n_per: int = 200, periods: int = 60, offset: float = 0.0):
    t = np.linspace(0, periods / f, periods * n_per + 1)
    return t, offset + np.sin(2 * math.pi * f * t)


def _pp_after(t, y, frac=0.5):
    return float(np.ptp(y[t >= t[-1] * frac]))


def _two_pole(x: float) -> float:
    """|H| of two equal poles scaled so the cascade is -3 dB at x = 1 (x = f/fc for a low-pass)."""
    return 1.0 / (1.0 + (x * math.sqrt(math.sqrt(2) - 1)) ** 2)


@pytest.mark.parametrize("ratio, expect", [(1.0, 1 / math.sqrt(2)), (0.1, _two_pole(0.1)), (10.0, _two_pole(10.0))])
def test_low_pass_corner_is_its_minus_3db_point(ratio, expect):
    """Second order, critically damped, scaled so the corner is -3 dB; -40 dB/decade far above it."""
    f = 1e6 * ratio
    t, x = _sine(f)
    y = apply_band(t, x, BandSpec(f_hi=1e6))
    assert _pp_after(t, y) / 2 == pytest.approx(expect, rel=0.03)


@pytest.mark.parametrize("ratio, expect", [(1.0, 1 / math.sqrt(2)), (10.0, _two_pole(0.1)), (0.1, _two_pole(10.0))])
def test_high_pass_corner_is_its_minus_3db_point(ratio, expect):
    f = 1e3 * ratio
    t, x = _sine(f, periods=200)
    y = apply_band(t, x, BandSpec(f_lo=1e3))
    assert _pp_after(t, y, 0.8) / 2 == pytest.approx(expect, rel=0.03)


def test_high_pass_turns_a_settling_ramp_into_ripple():
    """temp_amp_pp_s1 in the dual-fan deck measures a reference still settling: a ramp plus ripple."""
    t = np.linspace(0, 8e-3, 400_001)
    ripple = 1e-4 * np.sin(2 * math.pi * 25e3 * t)
    x = 0.25 * (1 - np.exp(-t / 3e-3)) + ripple
    row = BandRow("pp", "PP", "v(x)", 6e-3, 8e-3)
    raw = float(np.ptp(x[t >= 6e-3]))
    filtered = band_value(t, x, row, BandSpec(f_lo=2e3))
    assert raw > 5e-3  # the drift dominates the raw PP
    assert filtered == pytest.approx(2e-4, rel=0.15)  # ripple plus a little of the drift (53 Hz pole)


def test_uneven_steps_and_repeated_instants():
    """ngspice's steps are uneven and it can write several rows at one instant; the last one is the
    value the run goes on from (a source step at a breakpoint), and the band reads only that."""
    rng = np.random.default_rng(1)
    t = np.sort(rng.uniform(0, 1e-3, 20_000))
    t[0] = 0.0
    x = 0.01 * np.sin(2 * math.pi * 10e3 * t)
    k = 12_000
    t2 = np.insert(t, [k - 1, k - 1], [t[k - 1], t[k - 1]])  # two trial rows before the real one
    x2 = np.insert(x, [k - 1, k - 1], [5.0, -5.0])
    row = BandRow("pp", "PP", "v(x)", 0.5e-3, 1e-3)
    spec = BandSpec(f_hi=20e6)
    assert band_value(t2, x2, row, spec) == pytest.approx(band_value(t, x, row, spec), rel=1e-3)
    assert band_value(t, x, row, spec) == pytest.approx(0.02, rel=0.01)


def test_band_rows_reads_pp_and_rms_of_one_vector():
    deck = "\n".join([
        ".meas tran v12_pp PP v(v12) FROM=14m TO=15m",
        ".MEASURE TRAN irms RMS i(vis2) from=1u to=2u",
        ".meas tran v12_avg AVG v(v12) FROM=14m TO=15m",  # not a ripple row
        ".meas tran diff_pp PP v(a,b) FROM=1m TO=2m",  # two-node: ngspice cannot PP it either
        ".meas tran no_window PP v(a)",
        "* .meas tran commented PP v(a) FROM=1m TO=2m",
    ])
    rows = band_rows(deck)
    assert [(r.name, r.func, r.vector, r.t_from, r.t_to) for r in rows] == [
        ("v12_pp", "PP", "v(v12)", pytest.approx(14e-3), pytest.approx(15e-3)),
        ("irms", "RMS", "i(vis2)", pytest.approx(1e-6), pytest.approx(2e-6)),
    ]


def test_band_settings_validate_and_resolve_rows():
    s = BandSettings.from_dict({"default": PRESETS["ripple"], "rows": {"V12_PP": {"f_lo": None, "f_hi": None}}})
    assert s.active and s.for_row("v12_pp") == BandSpec() and s.for_row("other") == BandSpec(2e3, 20e6)
    assert BandSettings.from_dict({"default": "scope_20mhz"}).default == BandSpec(None, 20e6)
    assert not BandSettings.from_dict(None).active
    with pytest.raises(ValueError, match="below"):
        BandSettings.from_dict({"default": {"f_lo": 1e6, "f_hi": 1e3}})
    with pytest.raises(ValueError, match="positive"):
        BandSpec.from_dict({"f_lo": -5})
    assert BandSpec(2e3, 20e6).label() == "2 kHz to 20 MHz" and BandSpec().label() == "full band"


@needs_ngspice
def test_run_deck_returns_band_values_next_to_ngspice_ones():
    deck = "\n".join([
        "* ripple on a ramp",
        "V1 a 0 SIN(1 0.01 100k)",
        "B2 b 0 V=v(a) + 0.5*time/1m",
        "R1 a 0 1k",
        "R2 b 0 1k",
        ".tran 10n 2m 0 10n",
        ".meas tran a_pp PP v(a) FROM=1m TO=2m",
        ".meas tran b_pp PP v(b) FROM=1m TO=2m",
        ".meas tran b_avg AVG v(b) FROM=1m TO=2m",
        ".end",
    ]) + "\n"
    plain = run_deck("t.cir", {"t.cir": deck})
    # no band: the rows are only checked (no zero-length rows, no spike here), not filtered
    assert {k: (e["value"], e["band"], e["clean"], e["spike"]) for k, e in plain["band_measurements"].items()} == {
        "a_pp": (None, None, None, None), "b_pp": (None, None, None, None)}
    res = run_deck("t.cir", {"t.cir": deck}, band=BandSettings.from_dict(
        {"default": {"f_lo": 2e3, "f_hi": None}, "rows": {"a_pp": {"f_lo": None, "f_hi": 100e3}}}))
    assert res["measurements"]["b_pp"] == pytest.approx(0.5126, rel=1e-2)  # ngspice's own value is kept
    bm = res["band_measurements"]
    assert set(bm) == {"a_pp", "b_pp"}  # AVG is never filtered
    assert bm["b_pp"]["value"] == pytest.approx(0.02, rel=0.05)  # the ramp is gone
    assert bm["a_pp"]["value"] == pytest.approx(0.02 / math.sqrt(2), rel=0.02)  # its own band: 100 kHz corner
    assert bm["a_pp"]["band"] == {"f_lo": None, "f_hi": 100e3}
    # rows are recomputed even when the caller plots other signals (the Δ audit plots its captures)
    only_a = run_deck("t.cir", {"t.cir": deck}, signals=["v(a)"], band=BandSettings.from_dict({"default": "scope_20mhz"}))
    assert set(only_a["band_measurements"]) == {"a_pp", "b_pp"}
    assert only_a["band_measurements"]["b_pp"]["value"] == pytest.approx(0.5126, rel=1e-2)
    assert [v["name"] for v in only_a["results"][0]["vectors"]] == ["v(a)"]  # and only v(a) is plotted


@needs_ngspice
def test_evaluation_scores_ripple_rows_in_the_band_and_keeps_the_raw_values():
    dmap, spec, part = _setup(BY_NAME["rc_lowpass"], "rev1")
    from virtual_bench.subcct_eval import evaluate_partition

    plain = evaluate_partition(dmap, spec, part)
    assert plain["band"] is None
    rep = evaluate_partition(dmap, spec, part, band={"default": PRESETS["scope_20mhz"]})
    assert rep["band"] == {"default": {"f_lo": None, "f_hi": 20e6}, "rows": {}}
    banded = [r for sc in rep["subccts"] for r in sc["rows"] if "raw" in r]
    pp_meas = {r.name for r in band_rows(dmap.design.to_spice())}
    assert {r["label"] for r in banded} == pp_meas & {r["label"] for sc in rep["subccts"] for r in sc["rows"]}
    for r in banded:
        assert r["band"] == {"f_lo": None, "f_hi": 20e6}
        assert set(r["raw"]) == {"whole", "isolated", "matrix"}


def _spiky(t_spike=1.2e-3, width=1.5e-9, height=0.5):
    """A 25 kHz, 50 mV pp triangle with one fast spike, on 100 ns steps refined around the spike."""
    t = np.unique(np.concatenate([np.arange(0, 2e-3, 1e-7), t_spike + np.arange(-5, 6) * width / 2]))
    x = 0.05 * np.abs(((t * 25e3) % 1.0) - 0.5) * 2
    x[np.abs(t - t_spike) < width / 2 + 1e-15] += height
    return t, x


def test_a_fast_spike_is_flagged_with_its_time_and_width():
    t, x = _spiky()
    row = BandRow("v12_pp", "PP", "v(v12)", 1e-3, 2e-3)
    got = inspect_row(t, x, row)
    sp = got["spike"]
    assert sp is not None and got["clean"] is None
    assert sp["t"] == pytest.approx(1.2e-3, abs=2e-9)
    assert sp["width_s"] == pytest.approx(1.5e-9, rel=0.5)
    assert sp["full_band"] == pytest.approx(0.55, rel=0.01)
    # a 20 MHz scope shows the triangle plus a small bump (0.5 V x 1.5 ns is only 0.75 nVs)
    assert 0.05 < sp["at_limit"] < 0.15
    # the same waveform with no spike: nothing to flag
    t2, x2 = _spiky(height=0.0)
    assert inspect_row(t2, x2, row)["spike"] is None
    # a window with no samples (a run cut short) is not an error
    assert inspect_row(t, x, BandRow("late", "PP", "v(v12)", 5e-3, 6e-3)) == {"clean": None, "dropped": 0, "spike": None}
    # RMS rows are not checked for spikes
    assert inspect_row(t, x, BandRow("v12_rms", "RMS", "v(v12)", 1e-3, 2e-3))["spike"] is None


def test_zero_length_rows_are_left_out_of_the_full_band_value():
    t = np.linspace(0, 1e-3, 1001)
    x = 0.025 * np.sin(2 * np.pi * 10e3 * t)
    # ngspice 47 at tight TMAX: extra rows at one instant holding rejected trial values
    k = 600
    t = np.insert(t, k, [t[k]] * 3)
    x = np.insert(x, k, [0.04, -0.03, 0.035])
    got = inspect_row(t, x, BandRow("pp", "PP", "v(a)", 0.0, 1e-3))
    assert got["dropped"] == 3
    assert got["clean"] == pytest.approx(0.05, rel=1e-3)  # not 0.07 as ngspice's .meas reads it
    assert np.ptp(x) == pytest.approx(0.07)


def test_row_checks_prefers_the_board_spike_and_words_the_flag():
    sp = {"t": 1.2e-3, "width_s": 1.5e-9, "full_band": 0.064, "at_limit": 0.047, "limit_hz": 20e6}
    runs = {
        "whole": {"v12_pp": {"clean": None, "dropped": 0, "spike": dict(sp, full_band=0.2), "unit": "V"}},
        "board": {"v12_pp": {"clean": 0.05, "dropped": 2, "spike": sp, "unit": "V"}},
        "isolated": None,
    }
    c = row_checks("v12_pp", runs)
    assert c["clean"] == {"board": 0.05} and c["dropped"] == {"board": 2}
    assert c["spike"]["run"] == "board"
    note = spike_note(c["spike"])
    assert note.startswith("fast spike in the board run, 1.5 ns wide at 1.2 ms: full band reads 64 mV, 47 mV below 20 MHz.")
    assert "check it on the real board" in note
    assert "(the band removes it)" in spike_note(c["spike"], {"f_lo": None, "f_hi": 20e6})
    assert row_checks("other", runs) == {"clean": {}, "dropped": {}, "spike": None}


@needs_ngspice
def test_run_deck_flags_a_nanosecond_spike():
    deck = "\n".join([
        "* 10 kHz ripple plus a 2 ns spike",
        "V1 a 0 SIN(0 0.025 10k)",
        "V2 b a PULSE(0 0.5 150u 1n 1n 2n 1)",
        "R1 b 0 1k",
        ".tran 100n 300u 0 100n",
        ".meas tran b_pp PP v(b) FROM=100u TO=300u",
        ".end",
    ]) + "\n"
    res = run_deck("t.cir", {"t.cir": deck})
    sp = res["band_measurements"]["b_pp"]["spike"]
    assert res["measurements"]["b_pp"] == pytest.approx(0.525, rel=0.02)  # spike on a sine zero crossing
    assert sp is not None and sp["t"] == pytest.approx(150.001e-6, abs=3e-9)
    assert sp["width_s"] < 10e-9
