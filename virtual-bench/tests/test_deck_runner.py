"""Stage-1 import (ADR-002, issue #43): run uploaded SPICE decks as they are, in a sandbox."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from virtual_bench.deck_runner import (
    DeckRejected,
    DeckRunError,
    analyse_deck,
    choose_signals,
    parse_measurements,
    run_deck,
)
from virtual_bench.spice_sim import _ensure_ngspice

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DUAL_FAN = Path(__file__).resolve().parents[2] / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"


def _has_ngspice() -> bool:
    try:
        _ensure_ngspice()
        return True
    except RuntimeError:
        return False


needs_ngspice = pytest.mark.skipif(not _has_ngspice(), reason="ngspice not found (NGSPICE_BIN, ngspice_con, ngspice)")


def _bundle() -> dict:
    return {
        "buck_opamp.cir": (FIXTURES / "buck_opamp.cir").read_text(encoding="utf-8"),
        "opamp_macro.lib": (FIXTURES / "opamp_macro.lib").read_text(encoding="utf-8"),
    }


RC_DECK = """RC low-pass
V1 in 0 PULSE(0 1 0 1u 1u 1m 2m) AC 1
R1 in out 1k
C1 out 0 1u
{analyses}
.end
"""


# ---------------------------------------------------------------------------
# Running decks
# ---------------------------------------------------------------------------


@needs_ngspice
def test_buck_opamp_deck_with_subckt_model_param_include_runs():
    res = run_deck("buck_opamp.cir", _bundle())
    m = res["measurements"]
    # 12 V x 0.42 duty, minus switch / diode / inductor losses
    assert 4.6 < m["v5_avg"] < 5.04
    # divider 1/4 then gain 2 -> half of v5; par() .meas works with the trimmed .save list
    assert m["ratio"] == pytest.approx(0.5, abs=0.005)
    assert m["amp_avg"] == pytest.approx(m["v5_avg"] / 2, rel=0.01)
    assert 0 < m["v5_pp"] < 0.2
    assert res["analyses_in_deck"] == ["tran"]
    tran = res["results"][0]
    assert tran["analysis"] == "tran" and tran["scale"] == {"name": "time", "unit": "s"}
    names = {v["name"]: v for v in tran["vectors"]}
    assert {"v(v5)", "v(amp)"} <= set(names)
    v5 = names["v(v5)"]
    assert v5["unit"] == "V" and len(v5["x"]) == len(v5["y"]) <= 2000
    assert tran["points_total"] > 2000  # decimated (min/max per bin)
    assert max(v5["x"]) == pytest.approx(1.5e-3, rel=1e-3)
    assert not any(k for k, v in m.items() if v is None)


@needs_ngspice
def test_requested_signals_and_point_budget():
    res = run_deck("buck_opamp.cir", _bundle(), signals=["mid", "i(VIN)"], max_points=300)
    vecs = {v["name"]: v for v in res["results"][0]["vectors"]}
    assert set(vecs) == {"v(mid)", "i(vin)"}
    assert vecs["i(vin)"]["unit"] == "A"
    assert all(len(v["x"]) <= 300 for v in vecs.values())
    # .meas still reads v(v5)/v(amp) even though they are not plotted
    assert res["measurements"]["v5_avg"] is not None


@needs_ngspice
def test_op_and_ac_analyses_return_values_and_complex_vectors():
    deck = RC_DECK.format(analyses=".op\n.ac dec 10 10 100k")
    res = run_deck("rc.cir", {"rc.cir": deck})
    kinds = [r["analysis"] for r in res["results"]]
    assert kinds == ["op", "ac"]
    op = res["results"][0]
    assert op["values"]["v(out)"]["unit"] == "V"
    ac = res["results"][1]
    assert ac["scale"]["unit"] == "Hz"
    out = next(v for v in ac["vectors"] if v["name"] == "v(out)")
    assert out["y_kind"] == "magnitude" and "phase_deg" in out
    i_1k = min(range(len(out["x"])), key=lambda i: abs(out["x"][i] - 1e3))
    assert out["y"][i_1k] == pytest.approx(1 / (1 + (2 * 3.14159265 * 1e3 * 1e-3) ** 2) ** 0.5, rel=0.01)


@needs_ngspice
def test_ac_meas_with_vdb_works_with_trimmed_save_list():
    # ngspice-42 can skip AC .meas when .op or .tran is in the same deck; that is ngspice's own
    # behaviour (plain `ngspice -b` does the same), so this deck only has the AC analysis.
    deck = RC_DECK.format(analyses=".ac dec 20 10 100k\n.meas ac f3db WHEN vdb(out)=-3")
    res = run_deck("rc.cir", {"rc.cir": deck})
    assert res["measurements"]["f3db"] == pytest.approx(159.15, rel=0.02)


# ---------------------------------------------------------------------------
# Sandbox rules (no ngspice needed: rejected before anything runs)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        ".control\nshell rm -rf /\n.endc",
        ".CONTROL\nrun\n.ENDC",
        "shell calc.exe",
        "system ls",
        ".endc",
    ],
)
def test_control_and_shell_lines_are_rejected(line):
    deck = RC_DECK.format(analyses=f".tran 1u 1m\n{line}")
    with pytest.raises(DeckRejected):
        run_deck("rc.cir", {"rc.cir": deck})


def test_control_rejected_inside_include_files_too():
    bundle = _bundle()
    bundle["opamp_macro.lib"] += "\n.control\nshell whoami\n.endc\n"
    with pytest.raises(DeckRejected, match="opamp_macro.lib"):
        run_deck("buck_opamp.cir", bundle)


def test_ng_script_decks_are_rejected():
    with pytest.raises(DeckRejected, match="ng_script"):
        run_deck("s.cir", {"s.cir": "*ng_script\nshell ls\n.end\n"})


@pytest.mark.parametrize(
    "include",
    [
        ".include /etc/passwd",
        ".include C:\\Windows\\win.ini",
        ".include ../secrets.lib",
        ".include ~/.spiceinit",
        ".lib /usr/share/ngspice/models.lib tt",
        ".include not_uploaded.lib",
    ],
)
def test_includes_must_be_uploaded_files(include):
    deck = RC_DECK.format(analyses=f"{include}\n.tran 1u 1m")
    with pytest.raises(DeckRejected):
        run_deck("rc.cir", {"rc.cir": deck})


def test_file_parameters_must_be_uploaded_files():
    deck = RC_DECK.format(analyses=".model src filesource (file=\"/etc/hosts\")\n.tran 1u 1m")
    with pytest.raises(DeckRejected, match="/etc/hosts"):
        run_deck("rc.cir", {"rc.cir": deck})


@pytest.mark.parametrize("name", ["../x.cir", "/abs.cir", ".spiceinit", "spinit", "a/../../b.lib", "tessera_tran.raw"])
def test_unsafe_file_names_are_rejected(name):
    files = {"rc.cir": RC_DECK.format(analyses=".tran 1u 1m"), name: "* lib\n"}
    with pytest.raises(DeckRejected):
        run_deck("rc.cir", files)


def test_missing_subcircuit_and_model_give_clear_errors():
    deck = "missing parts\nV1 a 0 5\nX1 a b VENDOR_LDO\nD1 b 0 BAT54\nR1 b 0 1k\n.tran 1u 1m\n.end\n"
    with pytest.raises(DeckRejected) as exc:
        run_deck("m.cir", {"m.cir": deck})
    msg = str(exc.value)
    assert "VENDOR_LDO" in msg and "X1" in msg and "BAT54" in msg


def test_deck_without_analysis_is_rejected():
    with pytest.raises(DeckRejected, match="no analysis"):
        run_deck("rc.cir", {"rc.cir": RC_DECK.format(analyses="")})


def test_signal_names_are_validated():
    with pytest.raises(DeckRejected):
        run_deck("rc.cir", {"rc.cir": RC_DECK.format(analyses=".tran 1u 1m")}, signals=["out\nshell ls"])


# ---------------------------------------------------------------------------
# Caps
# ---------------------------------------------------------------------------

SLOW_DECK = """long transient
V1 in 0 SIN(0 1 100k)
R1 in out 1k
C1 out 0 1n
.tran 10u 200m 0 1n
.end
"""


@needs_ngspice
def test_wall_clock_timeout_kills_the_run():
    with pytest.raises(DeckRunError, match="timed out"):
        run_deck("slow.cir", {"slow.cir": SLOW_DECK}, timeout_s=1.5)


@needs_ngspice
def test_output_cap_stops_the_run():
    with pytest.raises(DeckRunError, match="output passed"):
        run_deck("slow.cir", {"slow.cir": SLOW_DECK.replace("10u 200m", "1n 2m")}, max_output_mb=0.05, timeout_s=60)


@needs_ngspice
@pytest.mark.skipif(os.name == "nt", reason="POSIX RLIMIT_AS; Windows polls the working set instead")
def test_memory_cap_stops_the_run():
    with pytest.raises(DeckRunError, match="memory"):
        # 200 M output points: ngspice tries to reserve ~1.6 GB up front
        run_deck("slow.cir", {"slow.cir": SLOW_DECK.replace("10u 200m", "1n 200m")}, max_memory_mb=256, timeout_s=60)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def test_analyse_counts_top_level_only_and_finds_meas_vectors():
    text = DUAL_FAN.read_text(encoding="utf-8")
    info = analyse_deck("d.cir", {"d.cir": text})
    assert info.analyses == ["tran"]
    assert "tps5430" in info.subckts_defined and "buck_stage" in info.subckts_defined
    assert "v12" in info.top_nodes and "xb12.lx" not in info.top_nodes
    assert "v(xmcu.t_c)" in info.meas_vectors and "i(viin)" in info.meas_vectors
    assert info.par_count == 7  # duty1/duty2 .meas lines use par('v(pwm)/3.3')
    sigs = choose_signals(info, None)
    assert 0 < len(sigs) <= 12 and all(re.fullmatch(r"v\([a-z0-9_]+\)", s) for s in sigs)


def test_parse_measurements_reports_failures_as_none():
    log = "v5_avg              =  4.852437e+00 from=  1.2e-03 to=  1.5e-03\n .meas tran bad avg v(x) failed!\n"
    assert parse_measurements(log, ["v5_avg", "bad"]) == {"bad": None, "v5_avg": 4.852437}


# ---------------------------------------------------------------------------
# Whole-design reference: the dual-fan deck as it is (about 2-3 minutes)
# ---------------------------------------------------------------------------


@needs_ngspice
@pytest.mark.skipif(os.environ.get("TESSERA_SLOW_SPICE") != "1", reason="slow: set TESSERA_SLOW_SPICE=1")
def test_dual_fan_deck_runs_as_is():
    res = run_deck(DUAL_FAN.name, {DUAL_FAN.name: DUAL_FAN.read_text(encoding="utf-8")})
    m = res["measurements"]
    failed = [k for k, v in m.items() if v is None]
    assert not failed, failed
    assert len(m) >= 50
    assert m["v12_avg"] == pytest.approx(12.0, abs=0.15)
    assert m["v5_avg"] == pytest.approx(5.0, abs=0.05)
    assert m["duty1_s2"] == pytest.approx(0.625, abs=0.01)
    assert m["duty2_s3"] == pytest.approx(0.16, abs=0.01)
    # short peaks need the native time grid, not an interpolated one
    assert m["ifan2_peak"] > 0.5
    tran = res["results"][0]
    assert tran["analysis"] == "tran" and tran["points_total"] > 100_000
    assert {"v(v12)", "v(v5)"} <= {v["name"] for v in tran["vectors"]}


# ---------------------------------------------------------------------------
# Issue #67: cancel a long run
# ---------------------------------------------------------------------------

CANCEL_DECK = "slow rc\nV1 in 0 SIN(0 1 1meg)\nR1 in out 1k\nC1 out 0 1n\n.tran 1n 50m 0 1n\n.end\n"


@needs_ngspice
def test_cancel_stops_ngspice_quickly():
    import threading
    import time

    from virtual_bench.deck_runner import DeckCancelled

    flag = threading.Event()
    threading.Timer(1.0, flag.set).start()
    t0 = time.perf_counter()
    with pytest.raises(DeckCancelled):
        run_deck("slow.cir", {"slow.cir": CANCEL_DECK}, cancel=flag)
    assert time.perf_counter() - t0 < 4.0  # well within "a few seconds"


def test_cancel_before_start_runs_nothing():
    import threading

    from virtual_bench.deck_runner import DeckCancelled

    flag = threading.Event()
    flag.set()
    with pytest.raises(DeckCancelled):
        run_deck("slow.cir", {"slow.cir": CANCEL_DECK}, cancel=flag)



# A KiCad-derived deck: the no-connect pad of a part becomes a net named "unconnected-(...)".
KICAD_STYLE_DECK = (
    "* kicad-style net names\n"
    ".subckt PART a b nc\n"
    "R1 a b 1k\n"
    "R2 nc b 1Meg\n"
    ".ends PART\n"
    "V1 in 0 DC 5\n"
    "XU5 in out unconnected-(U5-NC-Pad4) PART\n"
    "R2 out 0 1k\n"
    ".tran 1u 10u\n"
    ".meas tran vout AVG v(out) FROM=5u TO=10u\n"
    ".end\n"
)


def test_default_signals_skip_kicad_unconnected_names():
    # ngspice runs such a deck, but the name cannot go in the control block's vector list
    # (Simulate as-is came back with no results).
    info = analyse_deck("k.cir", {"k.cir": KICAD_STYLE_DECK})
    assert "unconnected-(u5-nc-pad4)" in info.top_nodes
    assert choose_signals(info, None) == ["v(out)", "v(in)"]


@needs_ngspice
def test_kicad_style_deck_runs_as_is():
    res = run_deck("k.cir", {"k.cir": KICAD_STYLE_DECK})
    assert res["measurements"]["vout"] == pytest.approx(2.5, rel=1e-3)
