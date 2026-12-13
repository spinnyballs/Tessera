"""PULSE sources with a pulse width of 0: ngspice changed what that means (2026-12 investigation).

Up to ngspice 45 a PW of 0 is "not given" (hold to TSTOP, no breakpoint on the falling edge); from
46 it is a zero-width pulse with breakpoints. The dual-fan demo's sawtooth ramps were written with
PW = 0, so the fan turn-on edge was stepped over on ngspice 42-45 and resolved on 46-47, and the
Sub-CCT S2 board ripple read -7 % on one and +30 % on the other. See
docs/investigations/2026-12-ngspice-pulse-zero-width.md.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from virtual_bench.deck_runner import run_deck, zero_width_pulses

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_deck_runner import needs_ngspice  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SPIKE = FIXTURES / "fan_pwm_spike.cir"
ZERO_PW = "Vrmp rmp 0 PULSE(0 1 0 {1/25k-10n} 10n 0 {1/25k})"


def _decks():
    roots = [FIXTURES, REPO / "docs" / "designs"]
    return sorted(p for r in roots for p in r.rglob("*") if p.suffix in (".cir", ".lib", ".sp", ".spice"))


# ----------------------------------------------------------------------------- detection


@pytest.mark.parametrize("line", [
    "V1 a 0 PULSE(0 1 0 1n 1n 0 1u)",
    "Vrmp rmp gnd PULSE(0 1 0 {1/FSW-5n} 5n 0 {1/FSW})",
    "v1 a 0 dc 0 pulse ( 0 1 0 1n 1n 0.0 1u ) ac 1",
    "I1 a 0 PULSE(0 1m 0, 1n, 1n, 0n, 1u)",
    "V1 a 0 PULSE 0 1 0 1n 1n 0 1u",
    "V1 a 0 PULSE(0 1 0 1n 1n {0} 1u)",
    "V1 a 0 PULSE(0 1\n+ 0 1n 1n 0 1u)",
])
def test_literal_zero_width_is_found(line):
    assert zero_width_pulses({"d.cir": f"title\n{line}\nR1 a 0 1k\n.end\n"}) == [line.split()[0]]


@pytest.mark.parametrize("line", [
    "V1 a 0 PULSE(0 1 0 1n 1n 10n 1u)",
    "V1 a 0 PULSE(0 1 0 1n 1n 0.5n 1u)",
    "V1 a 0 PULSE(0 1 0 1n 1n)",                 # width not given at all: every version holds to TSTOP
    "V1 a 0 PULSE(0 1 0 1n 1n {PW} 1u)",         # a parameter is not looked up
    "V1 a 0 PWL(0 0 1n 1 2n 1 3n 0 4n 0 5n 0)",
    "* V1 a 0 PULSE(0 1 0 1n 1n 0 1u)",
    "B1 a 0 V=v(pulse) > 0 ? 1 : 0",
])
def test_other_sources_are_not_flagged(line):
    assert zero_width_pulses({"d.cir": f"title\n{line}\nR1 a 0 1k\n.end\n"}) == []


def test_zero_width_inside_a_subcircuit_and_an_include_is_found():
    files = {"d.cir": "title\n.include m.lib\nX1 a 0 GEN\nR1 a 0 1k\n.tran 1n 1u\n.end\n",
             "m.lib": ".subckt GEN o g\nVr o g PULSE(0 1 0 90n 10n 0 100n)\n.ends\n"}
    assert zero_width_pulses(files) == ["Vr"]


def test_no_deck_in_the_repo_uses_a_zero_width_pulse():
    """The demo deck and every fixture give their sawtooth ramps an explicit width, so they mean the
    same thing on every ngspice version."""
    decks = _decks()
    assert any(p.name == "dual_fan_demo.cir" for p in decks)
    bad = {str(p.relative_to(REPO)): hit for p in decks
           if (hit := zero_width_pulses({p.name: p.read_text(encoding="utf-8")}))}
    assert not bad, bad


# ----------------------------------------------------------------------------- the runner's warning


@needs_ngspice
def test_run_deck_warns_about_a_zero_width_pulse_and_names_the_ngspice_version():
    deck = "saw\nVr r 0 PULSE(0 1 0 9.99u 10n 0 10u)\nR1 r 0 1k\n.tran 100n 50u\n.meas tran vmax MAX v(r)\n.end\n"
    res = run_deck("s.cir", {"s.cir": deck})
    w = [x for x in res["warnings"] if "pulse width of 0" in x]
    assert len(w) == 1 and "(Vr)" in w[0] and f"ngspice {res['ngspice_version']}" in w[0]
    ok = run_deck("s.cir", {"s.cir": deck.replace("9.99u 10n 0 10u", "9.99u 10n 10n 10u")})
    assert not [x for x in ok["warnings"] if "pulse width of 0" in x]
    assert res["measurements"]["vmax"] == pytest.approx(1.0, abs=0.02)
    assert ok["measurements"]["vmax"] == pytest.approx(1.0, abs=1e-3)


# ----------------------------------------------------------------------------- the spike itself


@needs_ngspice
def test_fan_turn_on_spike_is_resolved_with_an_explicit_width():
    """With the explicit width (rise, hold 10 ns, reset on a breakpoint at the period) ngspice 42-47
    all resolve the turn-on edge and agree on the diode-charge spike: 0.536 A on 42-45, 0.546 A on
    46-47 at the demo's reltol, against 0.536 A converged. In a 20 MHz bandwidth the rail ripple
    does not see the spike at all."""
    text = SPIKE.read_text(encoding="utf-8")
    res = run_deck("f.cir", {"f.cir": text}, signals=["i(vis2)"])
    m = res["measurements"]
    assert m["ipk_late"] == pytest.approx(0.54, rel=0.04)
    assert m["v12pp"] > 5 * m["v12bw"]                      # raw peak-to-peak is mostly the spike
    assert m["v12bw"] == pytest.approx(10.85e-3, rel=0.04)  # 10.8-10.9 mV on every version
    assert not [x for x in res["warnings"] if "pulse width of 0" in x]


@needs_ngspice
def test_zero_width_ramp_depends_on_the_ngspice_version():
    """The same deck with PW = 0: stepped over up to ngspice 45 (0.08 A), resolved from 46 (0.41 A).
    This is the version difference; the test pins both sides so a third behaviour is noticed."""
    text = SPIKE.read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("Vrmp "))
    res = run_deck("f.cir", {"f.cir": text.replace(line, ZERO_PW)}, signals=["i(vis2)"])
    ver = re.match(r"\d+", res["ngspice_version"] or "")
    major = int(ver.group(0)) if ver else 0
    ipk = res["measurements"]["ipk_late"]
    if major >= 46:
        assert 0.30 < ipk < 0.60
    elif major:
        assert ipk < 0.15
    assert [x for x in res["warnings"] if "pulse width of 0" in x]
    assert res["measurements"]["v12bw"] == pytest.approx(10.6e-3, rel=0.08)
