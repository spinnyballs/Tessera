"""Replayed waveforms and ngspice's breakpoint spacing (dual-fan S1, "Timestep too small" at 31.28 ms).

ngspice stops on every PWL corner. Each source asks for its next corner as ``now + corner - now0``, so two
sources that reach one corner from different previous corners ask for it a rounding error apart. ngspice
merges requests closer than MINBREAK, which it sets to 1e-10 x TMAX (1e-17 s for the dual-fan's 100 ns).
Past 2^-5 s = 31.25 ms the rounding error is 1.39e-17 s: the corner stays in the queue twice, ngspice takes
a step of a tenth of that (less than the time value can resolve), and a capacitor between a replayed source
and a switching node cannot converge. See docs/investigations/2026-12-dual-fan-s1-breakpoints.md.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from virtual_bench import subcct_eval
from virtual_bench.deck_runner import DeckRunError, _ngspice_version, run_deck
from virtual_bench.spice_sim import _ensure_ngspice
from virtual_bench.subcct_eval import _pwl, evaluate_partition, replay_options

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dual_fan_ref import DUAL_FAN  # noqa: E402
from test_deck_runner import needs_ngspice  # noqa: E402
from test_subcct_eval import _setup  # noqa: E402


def _from_design(pattern: str) -> str:
    return "\n".join(m.group(0) for m in re.finditer(pattern, DUAL_FAN.read_text(encoding="utf-8"), re.S | re.M))


def _replay_deck(shift: float, tstop: float, options: str = "", seed: int = 3) -> str:
    """The dual-fan's fan-2 driver and CPAR, with replay-like PWLs: bursts of corners at each PWM edge,
    each source keeping its own subset of the shared time grid (what ``compress_pwl`` leaves)."""
    rng = np.random.default_rng(seed)
    grid, pwm_t, pwm_y = [0.0], [0.0], [0.0]
    for k in range(20):
        on = 31.24e-3 + shift + k * 40e-6
        off = on + 16e-6
        for edge in (on, off):
            grid += [edge, *(edge + np.cumsum(rng.uniform(2e-11, 3e-10, 12)))]
        pwm_t += [on - 2e-10, on, off, off + 2e-10]
        pwm_y += [0.0, 3.3, 3.3, 0.0]
    t = np.array(grid)

    def replay(level: float) -> str:
        keep = rng.random(len(t)) < 0.6
        keep[0] = True
        y = level + 0.02 * rng.standard_normal(len(t))
        return _pwl(t[keep], y[keep]).replace(" ", "\n+ ")

    return "\n".join([
        "* fan-2 driver with replayed inputs and a stray coupling capacitor",
        _from_design(r"^\.model (?:SS14|AO3400|SWOD) [^\n]*(?:\n\+[^\n]*)*"),
        _from_design(r"^\.subckt FAN_LS_DRIVER .*?^\.ends FAN_LS_DRIVER"),
        _from_design(r"^\.subckt FAN_BLDC .*?^\.ends FAN_BLDC"),
        f"V_BND_tc_p tc_p 0 {replay(2.46)}",
        f"V_BND_v12 v12 0 {replay(12.05)}",
        f"V_BND_pwm2 pwm2 0 {_pwl(np.array(pwm_t), np.array(pwm_y))}",
        "V5 v5 0 5",
        "CPAR fan2_n tc_p 0.5p",
        "RSH2 v12 fan2_s 0.1",
        "VIS2 fan2_s fan2_p DC 0",
        "XDRV2 pwm2 fan2_p fan2_n v5 0 FAN_LS_DRIVER",
        "XFAN2 fan2_p fan2_n tach2 FAN_BLDC VR=12 IR=0.25 RPM=3000 TAU=2m LW=2m",
        ".options reltol=2e-3 abstol=1n vntol=10u chgtol=1e-14 itl4=40 method=gear",
        f".tran 100n {tstop:.6g} 0 100n",
        f".meas tran ton AVG v(fan2_n) FROM={tstop - 0.4e-3:.6g} TO={tstop:.6g}",
        options,
        ".end",
    ]) + "\n"


def _run(text: str) -> dict:
    return run_deck("replay.cir", {"replay.cir": text}, timeout_s=120, internal=True)


# ------------------------------------------------------------------------------- the option


def test_minbreak_clears_the_rounding_of_the_time_value_and_stays_below_the_corners():
    line = replay_options([], 32e-3)
    assert len(line) == 1
    minbreak = float(re.fullmatch(r"\.options minbreak=(\S+)", line[0]).group(1))
    assert minbreak > 1000 * np.spacing(2 * 32e-3)  # `now + corner` is rounded at twice the time
    assert minbreak < 1e-12  # real corners of a captured edge are picoseconds apart
    # it scales with the run, so a long simulation gets the same margin
    slow = float(replay_options([], 10.0)[0].split("=")[1])
    assert slow > 1000 * np.spacing(20.0)


def test_no_option_without_a_replayed_waveform_or_over_the_designs_own():
    assert replay_options([], 0.0) == []
    own = [SimpleNamespace(keyword=".options", text=".options reltol=1e-3 MINBREAK = 1e-13")]
    assert replay_options(own, 32e-3) == []
    other = [SimpleNamespace(keyword=".options", text=".options reltol=1e-3")]
    assert len(replay_options(other, 32e-3)) == 1


def test_evaluation_decks_with_replays_carry_the_option(monkeypatch):
    """Both runs of dual-fan S1 (and S2), without ngspice: the whole run is a stand-in."""
    dmap, spec, part = _setup(DUAL_FAN, "tessera-24")
    t = np.linspace(0, 32e-3, 9)
    decks = {}

    def fake(name, files, *, capture=(), **_kw):
        if name != "whole.cir":
            decks[name] = files[name]
            raise DeckRunError("not run")
        return {"measurements": {}, "elapsed_s": 0.0,
                "captures": {c: {"t": t.tolist(), "y": np.sin(t * 1e3).tolist()} for c in capture}}

    monkeypatch.setattr(subcct_eval, "run_deck", fake)
    evaluate_partition(dmap, spec, part)
    assert set(decks) == {"S1_ideal.cir", "S1_matrix.cir", "S2_ideal.cir", "S2_matrix.cir"}
    for name, text in decks.items():
        assert text.count("\n.options minbreak=") == 1, name


# ------------------------------------------------------------------------------- in ngspice


@needs_ngspice
def test_replay_past_31_ms_runs_with_the_option():
    res = _run(_replay_deck(0.0, 32e-3, replay_options([], 32e-3)[0]))
    assert 0 < res["measurements"]["ton"] < 13


def _stops(text: str) -> bool:
    try:
        _run(text)
    except DeckRunError as e:
        assert "timestep too small" in str(e).lower()
        return True
    return False


@needs_ngspice
def test_the_failure_is_the_time_rounding_not_the_waveform():
    """The same corners finish when they end before 2^-5 s and stop ngspice after it."""
    assert not _stops(_replay_deck(-1.24e-3, 30.9e-3))
    if not any(_stops(_replay_deck(0.0, 32e-3, seed=k)) for k in (3, 1, 2)):
        # a later ngspice may merge the doubled corner itself; then the option is only redundant
        version = int(re.search(r"\d+", _ngspice_version(_ensure_ngspice())).group(0))
        assert version > 47, "ngspice up to 47 stops on these decks: is the deck still a reproducer?"
