"""Checks for the dual-fan reference design decks (docs/designs/dual-fan-demo).

The whole-design transient deck takes a few minutes in ngspice, so it only runs when
``TESSERA_SLOW_SPICE=1``. The front-end AC bench runs in well under a second.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict

import pytest

DESIGN_DIR = Path(__file__).resolve().parents[2] / "docs" / "designs" / "dual-fan-demo"
MAIN_DECK = DESIGN_DIR / "dual_fan_demo.cir"
AC_DECK = DESIGN_DIR / "dual_fan_frontend_ac.cir"

def _ngspice_exe() -> str | None:
    """Same order as virtual_bench.spice_sim: NGSPICE_BIN, then ngspice_con (Windows console
    build, since the GUI ngspice.exe writes nothing to stdout), then ngspice."""
    env_bin = os.environ.get("NGSPICE_BIN")
    if env_bin:
        return env_bin if os.path.isfile(env_bin) else shutil.which(env_bin)
    names = ("ngspice_con", "ngspice") if os.name == "nt" else ("ngspice",)
    return next((exe for exe in map(shutil.which, names) if exe), None)


needs_ngspice = pytest.mark.skipif(_ngspice_exe() is None, reason="ngspice not on PATH")


def _subckts(text: str) -> Dict[str, str]:
    return {
        m.group(1): m.group(0)
        for m in re.finditer(r"^\.subckt (\S+)\b.*?^\.ends \1[ \t]*$", text, re.S | re.M)
    }


def _run_ngspice(deck: Path, tmp_path: Path, timeout_s: int) -> Dict[str, float]:
    proc = subprocess.run(
        [_ngspice_exe(), "-b", str(deck)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-3000:]
    assert "aborted" not in out, out[-3000:]
    meas: Dict[str, float] = {}
    for m in re.finditer(r"^(\w+)\s+=\s+([-+0-9.eE]+)", out, re.M):
        meas[m.group(1).lower()] = float(m.group(2))
    return meas


def test_decks_are_sandbox_compatible():
    """Stage-1 import (ADR-002) runs decks in batch mode and rejects .control/shell."""
    for deck in (MAIN_DECK, AC_DECK):
        lines = deck.read_text(encoding="utf-8").lower().splitlines()
        text = "\n".join(ln for ln in lines if not ln.lstrip().startswith("*"))
        assert ".control" not in text and ".endc" not in text, deck.name
        assert not re.search(r"^\s*(shell|system)\b", text, re.M), deck.name
        assert ".include" not in text and ".lib " not in text, deck.name
        assert text.rstrip().endswith(".end"), deck.name


def test_ac_bench_subckts_match_main_deck():
    main = _subckts(MAIN_DECK.read_text(encoding="utf-8"))
    bench = _subckts(AC_DECK.read_text(encoding="utf-8"))
    assert bench, "no .subckt blocks in the AC bench"
    for name, body in bench.items():
        assert main.get(name) == body, f".subckt {name} differs from dual_fan_demo.cir"


def test_main_deck_is_hierarchical():
    names = set(_subckts(MAIN_DECK.read_text(encoding="utf-8")))
    for section in ("BUCK_STAGE", "TPS5430", "TLV755", "INAMP_3OA", "LIGHT_TIA", "ADS1115",
                    "RP2040", "I2C_LSHIFT", "SHT40", "FAN_LS_DRIVER", "FAN_BLDC"):
        assert section in names, section


@needs_ngspice
def test_frontend_ac_reference_values(tmp_path):
    m = _run_ngspice(AC_DECK, tmp_path, timeout_s=60)
    assert m["ina_gain"] == pytest.approx(1 + 2 * 49.9e3 / 150, rel=0.005)
    assert m["ina_f3db"] == pytest.approx(795.8, rel=0.03)  # 2 x 1k, 100 nF differential filter
    assert m["tia_gain"] == pytest.approx(47e3 * 1e-6, rel=0.005)
    assert m["tia_f3db"] == pytest.approx(338.6, rel=0.03)  # 47k || 10 nF


@needs_ngspice
@pytest.mark.skipif(os.environ.get("TESSERA_SLOW_SPICE") != "1", reason="slow: set TESSERA_SLOW_SPICE=1")
def test_main_deck_transient_reference_values(tmp_path):
    m = _run_ngspice(MAIN_DECK, tmp_path, timeout_s=1200)
    assert m["v12_avg"] == pytest.approx(1.221 * (1 + 88.7 / 10), rel=0.01)
    assert m["v5_avg"] == pytest.approx(1.221 * (1 + 30.9 / 10), rel=0.01)
    assert m["v3v3_avg"] == pytest.approx(3.3, abs=0.02)
    assert m["v1v8_avg"] == pytest.approx(1.8, abs=0.02)
    assert m["tc_s2"] == pytest.approx(45.0, abs=0.5)
    assert m["tc_s4"] == pytest.approx(65.0, abs=0.5)
    for key, duty in (("duty1_s1", 0.25), ("duty1_s2", 0.625), ("duty1_s4", 1.0),
                      ("duty2_s1", 0.0), ("duty2_s2", 0.4), ("duty2_s3", 0.16), ("duty2_s4", 0.4)):
        assert m[key] == pytest.approx(duty, abs=0.02), key
    assert m["scl_l_max"] < 1.9  # level shifter keeps the 1.8 V side within its rail
    assert m["sda_h_min"] < 0.4  # SHT40 ack reaches the 3.3 V side as a valid low
    # CV/CC bench supply (ILIM = 5 A, soft start off): inrush is clamped at the limit
    # for ~0.5 ms, inside the preset's 1 ms expected-transient rule.
    assert m["iin_peak"] <= 5.0 * 1.01
    assert 0.2e-3 < m["cc_time"] < 1.0e-3
