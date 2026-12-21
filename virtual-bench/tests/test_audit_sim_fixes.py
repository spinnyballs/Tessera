"""Fixes for the 2026-12 audit's simulation false-PASS findings (docs/audit/2026-12).

SIM-01 value parsing, SIM-02 CH446Q ratings, SIM-03/G-2 current checks, SIM-04/RT-07 missing
measurements, RT-06/RT-08 multi-analysis decks and ngspice's reasons, G-3 partly simulated rows.
G-1, G-2 and G-6 are also guarded in test_golden_circuits.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from virtual_bench import subcct_eval
from virtual_bench.deck_runner import analysis_passes, deck_for_pass, normalize_bundle_values, run_deck
from virtual_bench.design_ir import parse_kicad_design, parse_spice_design
from virtual_bench.router import LogicalNet
from virtual_bench.spec import CH446Q_CHIP_I_MAX, SWITCH_MODELS, TILE_LIBRARY, build_board_spec
from virtual_bench.spice_expr import normalize_rkm_values, parse_number, rkm_to_spice
from virtual_bench.spice_sim import _ensure_ngspice
from virtual_bench.subcct_deck import build_subcct_deck
from virtual_bench.subcct_eval import evaluate_partition, switch_stress

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_circuits import BY_NAME, _setup  # noqa: E402


def _has_ngspice() -> bool:
    try:
        _ensure_ngspice()
        return True
    except RuntimeError:
        return False


needs_ngspice = pytest.mark.skipif(not _has_ngspice(), reason="ngspice not found")


# ----------------------------------------------------------------------------- SIM-01


@pytest.mark.parametrize("tok,out", [("4k7", "4.7k"), ("2R2", "2.2"), ("1meg5", "1.5meg"), ("4n7", "4.7n"),
                                     ("0R1", "0.1"), ("-1k5", "-1.5k")])
def test_rkm_values_are_rewritten_so_ngspice_reads_the_designers_value(tok, out):
    assert rkm_to_spice(tok) == out
    assert parse_number(out) == pytest.approx(parse_number(tok))


def test_rkm_rewrite_leaves_nodes_models_and_plain_values_alone():
    assert normalize_rkm_values("R1 1k2 b 10k") == ("R1 1k2 b 10k", [])
    assert normalize_rkm_values("V1 4k7 0 DC 1") == ("V1 4k7 0 DC 1", [])
    line, ch = normalize_rkm_values("C2 a 0 c=4u7")
    assert line == "C2 a 0 c=4.7u" and ch == [("4u7", "4.7u")]


def test_import_writes_rkm_values_in_ngspice_form_and_says_so():
    deck = "divider\nV1 in 0 DC 5\nR1 in mid 4k7\nR2 mid 0 4k7\n.op\n.end\n"
    d = parse_spice_design("d.cir", {"d.cir": deck})
    assert d.element("R1").rest == "4.7k"
    assert any("4k7 read as 4.7k" in i.message for i in d.report)
    k = parse_kicad_design("k.net", """(export (version "E")
      (components (comp (ref "R1") (value "2R2") (libsource (lib "Device") (part "R"))))
      (nets (net (code "1") (name "A") (node (ref "R1") (pin "1")))
            (net (code "2") (name "B") (node (ref "R1") (pin "2")))))""")
    assert k.element("R1").rest == "2.2"


@needs_ngspice
def test_ngspice_op_matches_ir_values():
    """The value the IR (and the build sheet) uses is the value ngspice simulates."""
    deck = "divider\nV1 in 0 DC 5\nR1 in mid 4k7\nR2 mid 0 2k2\n.op\n.meas op vmid FIND v(mid) AT=0\n.end\n"
    res = run_deck("d.cir", {"d.cir": deck})
    vals = [e for e in res["results"] if e["analysis"] == "op"][0]["values"]
    r1, r2 = parse_number("4k7"), parse_number("2k2")
    assert vals["v(mid)"]["value"] == pytest.approx(5 * r2 / (r1 + r2), rel=1e-4)
    assert any("4k7 -> 4.7k" in w for w in res["warnings"])


def test_bundle_normalization_skips_the_title_line():
    files, notes = normalize_bundle_values("m.cir", {"m.cir": "R1 title 4k7\nR1 a b 4k7\n", "lib.inc": "R9 x y 1k5\n"})
    assert files["m.cir"] == "R1 title 4k7\nR1 a b 4.7k\n"
    assert files["lib.inc"] == "R9 x y 1.5k\n"
    assert len(notes) == 2


# ----------------------------------------------------------------------------- RT-06 / RT-08

_AC_TRAN = """rc with two analyses
V1 in 0 DC 0 AC 1 SIN(0 1 1k)
R1 in out 1k
C1 out 0 159n
.ac dec 20 10 100k
.tran 1u 5m
.meas ac gain_dc FIND vdb(out) AT=10
.meas ac f3db WHEN vdb(out)=-3
.meas tran vpp PP v(out)
.meas tran never WHEN v(out)=5
.end
"""


def test_multi_analysis_deck_is_split_into_passes():
    assert analysis_passes(_AC_TRAN, ["ac", "tran"]) == [["ac"], ["tran"]]
    assert analysis_passes(_AC_TRAN.replace(".meas ac", "* .meas ac"), ["ac", "tran"]) == [["ac", "tran"]]
    ac_only = deck_for_pass(_AC_TRAN, ["ac"])
    assert "\n.ac dec" in ac_only and "\n.meas ac f3db" in ac_only
    assert "* [tessera: other analysis pass] .tran" in ac_only
    assert "* [tessera: other analysis pass] .meas tran vpp" in ac_only


@needs_ngspice
def test_ac_and_tran_measurements_both_come_back():
    res = run_deck("rc.cir", {"rc.cir": _AC_TRAN})
    m = res["measurements"]
    assert m["gain_dc"] == pytest.approx(0.0, abs=0.05)
    assert m["f3db"] == pytest.approx(1001, rel=0.02)
    assert m["vpp"] > 1.0
    assert m["never"] is None
    assert res["meas_errors"]["never"] == "out of interval"
    assert any("never (out of interval)" in w for w in res["warnings"])
    assert {e["analysis"] for e in res["results"]} == {"ac", "tran"}


# ----------------------------------------------------------------------------- SIM-04 / RT-07


def _nulling(run, *, deck_suffix: str, meas: str):
    def wrapped(name, files, **kw):
        res = run(name, files, **kw)
        if name.endswith(deck_suffix):
            res = dict(res)
            res["measurements"] = dict(res["measurements"], **{meas: None})
            res["meas_errors"] = {meas: "out of interval"}
        return res
    return wrapped


@needs_ngspice
def test_measurement_missing_on_the_board_fails_the_subcct(monkeypatch):
    dmap, spec, part = _setup(BY_NAME["rc_lowpass"], "rev1")
    monkeypatch.setattr(subcct_eval, "run_deck", _nulling(run_deck, deck_suffix="_matrix.cir", meas="gain"))
    ev = evaluate_partition(dmap, spec, part)
    row = next(r for r in ev["subccts"][0]["rows"] if r["label"] == "gain")
    assert row["verdict"] == "FAIL"
    assert "no value on the board" in row["note"] and "out of interval" in row["note"]
    assert ev["verdict"] == "FAIL"


@needs_ngspice
def test_measurement_failed_in_the_whole_design_blocks_pass(monkeypatch):
    dmap, spec, part = _setup(BY_NAME["rc_lowpass"], "rev1")
    monkeypatch.setattr(subcct_eval, "run_deck", _nulling(run_deck, deck_suffix="whole.cir", meas="gain"))
    ev = evaluate_partition(dmap, spec, part)
    row = next(r for r in ev["subccts"][0]["rows"] if r["label"] == "gain")
    assert row["verdict"] == "FAIL" and "failed in the whole design" in row["note"]
    assert ev["verdict"] == "FAIL"


# ----------------------------------------------------------------------------- SIM-02


def test_ch446q_rating_is_the_datasheet_absolute_maximum():
    assert SWITCH_MODELS["CH446Q_PASS"].i_max == pytest.approx(0.015)
    assert CH446Q_CHIP_I_MAX == pytest.approx(0.100)


@pytest.mark.parametrize("est,code,blocking", [(20.0, "CROSSPOINT_OVERCURRENT", True), (12.0, "CROSSPOINT_DERATING", False),
                                               (5.0, None, False)])
def test_ch446q_current_limits(est, code, blocking):
    from virtual_bench.bench_api import VirtualBench

    b = VirtualBench(build_board_spec("rev1"))
    _route_resistor_net(b, est)
    rep = b.run_erc()
    codes = {e.code for e in rep.errors} | {w.code for w in rep.warnings}
    if code is None:
        assert not codes & {"CROSSPOINT_OVERCURRENT", "CROSSPOINT_DERATING"}
    else:
        assert code in codes
        assert (code in {e.code for e in rep.errors}) is blocking


def _passive_tile_id() -> str:
    return next(pid for pid, t in TILE_LIBRARY.items() if t.tile_type == "1U-Passive" and len(t.pins) >= 2)


def _route_resistor_net(b, est_ma: float, *, n: int = 1, bays=("A0", "A1"), bound=None):
    pid = _passive_tile_id()
    for bay in bays:
        b.place_tile(bay, pid)
    pins = sorted(TILE_LIBRARY[pid].pins)
    for i in range(n):
        p = pins[i % len(pins)]
        b.connect_net(LogicalNet(f"N{i}", [(bays[0], p), (bays[1], p)] if i < len(pins) else [(bays[0], p), ("SCOPE_CH1", "IN")],
                                 est_current_ma=est_ma, max_voltage_v=3.0, current_bound_ma=bound,
                                 current_bound_why="R9 = 5 ohm to ground" if bound else ""))
    b.route_all()


def test_ch446q_chip_total_is_checked():
    from virtual_bench.bench_api import VirtualBench

    b = VirtualBench(build_board_spec("rev1"))
    _route_resistor_net(b, 14.0, n=8)
    rep = b.run_erc()
    banks = [e for e in rep.errors if e.code == "CROSSPOINT_CHIP_OVERCURRENT"]
    assert banks, rep.summary()
    assert "100mA per-chip limit" in banks[0].message


@pytest.mark.parametrize("bound,code,blocking", [(1200.0, "SWITCH_OVERCURRENT_RISK", True),
                                                 (30.0, "SWITCH_CURRENT_UNVERIFIED", False)])
def test_low_ohm_load_bound_is_checked_against_the_switch(bound, code, blocking):
    from virtual_bench.bench_api import VirtualBench

    b = VirtualBench(build_board_spec("rev1"))
    _route_resistor_net(b, 1.0, bound=bound)
    rep = b.run_erc()
    hits = [e for e in rep.errors + rep.warnings if e.code == code]
    assert hits and "R9 = 5 ohm to ground" in hits[0].message
    assert (hits[0].severity == "ERROR") is blocking


# ----------------------------------------------------------------------------- SIM-03 (board run)


def test_switch_stress_rows():
    stress = [
        {"meas": "a", "meas_rms": "a_rms", "net": "OUT", "endpoint": "A2.P1", "switch": "CH446Q_PASS", "limit_a": 0.015,
         "bank": "U_CH446Q_FULL_2"},
        {"meas": "b", "meas_rms": "b_rms", "net": "IN", "endpoint": "A2.P2", "switch": "CH446Q_PASS", "limit_a": 0.015,
         "bank": "U_CH446Q_FULL_2"},
        {"meas": "c", "meas_rms": "c_rms", "net": "X", "endpoint": "A2.P3", "switch": "CH446Q_PASS", "limit_a": 0.015,
         "bank": "U_CH446Q_FULL_2"},
    ]
    meas = {"a": 0.9, "a_rms": 0.6, "b": 0.02, "b_rms": 0.005, "c": 0.004, "c_rms": 0.003}
    rows, worst = switch_stress(stress, meas)
    verdicts = {r["id"]: r["verdict"] for r in rows}
    assert verdicts["switch:A2.P1:OUT"] == "FAIL"
    assert verdicts["switch:A2.P2:IN"] == "WARN"  # peak over the rating, RMS under it
    assert "switch:A2.P3:X" not in verdicts
    assert verdicts["chip:U_CH446Q_FULL_2"] == "FAIL"
    assert worst["endpoint"] == "A2.P1"


@pytest.mark.parametrize("rms, peak, verdict", [(2.0, 4.5, None), (2.0, 5.5, "WARN"), (3.2, 4.0, "FAIL")])
def test_power_switch_is_held_to_its_continuous_and_peak_ratings(rms, peak, verdict):
    m = SWITCH_MODELS["POWER_RELAY"]
    stress = [{"meas": "a", "meas_rms": "a_rms", "net": "SW", "endpoint": "P0.P2", "switch": m.name,
               "limit_a": m.i_max, "peak_limit_a": m.i_peak}]
    rows, worst = switch_stress(stress, {"a": peak, "a_rms": rms})
    assert [r["verdict"] for r in rows] == ([verdict] if verdict else [])
    assert worst["continuous_a"] == rms


@needs_ngspice
def test_power_switch_peak_ignores_edge_spikes_and_keeps_the_run_fast():
    """A buck's switch node charges the open switches' capacitance in a nanosecond: about 85 A in the raw
    probe. The filtered peak shows the inductor current, and the filter must not steer the time step."""
    from virtual_bench.design_map import map_design
    from virtual_bench.partitioner import partition_design

    deck_file = Path(__file__).parent / "fixtures" / "two_stage_buck.cir"
    dmap = map_design(parse_spice_design(deck_file.name, {deck_file.name: deck_file.read_text(encoding="utf-8")}))
    spec = build_board_spec("rev1")
    part = partition_design(dmap, spec)
    sc = next(s for s in part.subccts if "TPS5430_BUCK" in s.placement.tiles.values())
    deck = build_subcct_deck(dmap, spec, sc, mode="matrix")
    res = run_deck("s.cir", {"s.cir": deck.text}, timeout_s=60)  # about 3 s
    power = [e for e in deck.stress if e["switch"] == "POWER_RELAY"]
    assert power and all(e["peak_limit_a"] == 5.0 for e in power)
    for e in power:
        assert res["measurements"][e["meas"]] < 3.0, e


@needs_ngspice
def test_board_run_reports_switch_currents():
    dmap, spec, part = _setup(BY_NAME["rc_lowpass"], "rev1")
    ev = evaluate_partition(dmap, spec, part)
    sc = ev["subccts"][0]
    assert sc["switch_current"]["switch"] == "CH446Q_PASS"
    assert 0 < sc["switch_current"]["continuous_a"] < 0.015
    assert not [r for r in sc["rows"] if r["kind"] == "stress"]  # a 1 k RC stays far inside the rating


# ----------------------------------------------------------------------------- G-3


@needs_ngspice
def test_rows_reading_blank_parts_say_partly_simulated():
    dmap, spec, part = _setup(BY_NAME["diode_clipper"], "rev1")
    ev = evaluate_partition(dmap, spec, part)
    sc = ev["subccts"][0]
    rows = [r for r in sc["rows"] if r["kind"] == "meas"]
    assert rows and all("partly simulated" in (r.get("note") or "") for r in rows)
    assert any("not wired on the bench" in n for n in sc["notes"])
