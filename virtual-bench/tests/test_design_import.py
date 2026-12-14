"""Stage-2 import (ADR-002, issue #44): design IR, pin maps, automatic net wiring."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from virtual_bench.bench_api import VirtualBench
from virtual_bench.deck_runner import run_deck
from virtual_bench.design_ir import Design, flat_deck, flatten, parse_kicad_design, parse_spice_design
from virtual_bench.design_map import guess_rail_voltage, map_design
from virtual_bench.pin_maps import TILE_PIN_MAPS, map_pins, match_tile, pin_maps_catalog
from virtual_bench.placer import Placement, apply_placement, place_parts
from virtual_bench.spec import TILE_LIBRARY, build_board_spec
from virtual_bench.spice_expr import ExprError, evaluate, format_number, parse_number
from virtual_bench.spice_sim import _ensure_ngspice

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DESIGNS = Path(__file__).resolve().parents[2] / "docs" / "designs" / "dual-fan-demo"


def _has_ngspice() -> bool:
    try:
        _ensure_ngspice()
        return True
    except RuntimeError:
        return False


needs_ngspice = pytest.mark.skipif(not _has_ngspice(), reason="ngspice not found (NGSPICE_BIN, ngspice_con, ngspice)")

KICAD_AMP = """(export (version "E")
  (components
    (comp (ref "R1") (value "10k") (libsource (lib "Device") (part "R")))
    (comp (ref "C1") (value "100n") (libsource (lib "Device") (part "C")))
    (comp (ref "U1") (value "OPA172") (libsource (lib "Amplifier_Operational") (part "OPA172")))
  )
  (nets
    (net (code "1") (name "GND") (node (ref "C1") (pin "2")) (node (ref "U1") (pin "4") (pinfunction "V-")))
    (net (code "2") (name "/IN") (node (ref "R1") (pin "1")))
    (net (code "3") (name "/MID") (node (ref "R1") (pin "2")) (node (ref "C1") (pin "1"))
         (node (ref "U1") (pin "3") (pinfunction "+")))
    (net (code "4") (name "/OUT") (node (ref "U1") (pin "1") (pinfunction "OUT"))
         (node (ref "U1") (pin "2") (pinfunction "-")))
    (net (code "5") (name "+5V") (node (ref "U1") (pin "7") (pinfunction "V+")))
  ))"""


def _dual_fan() -> Design:
    src = (DESIGNS / "dual_fan_demo.cir").read_text(encoding="utf-8")
    return parse_spice_design("dual_fan_demo.cir", {"dual_fan_demo.cir": src})


def _fixture_bundle() -> dict:
    return {p.name: p.read_text(encoding="utf-8") for p in FIXTURES.iterdir() if p.is_file()}


# ---------------------------------------------------------------- expressions


def test_parse_number_spice_suffixes():
    assert parse_number("4k7") == pytest.approx(4700)
    assert parse_number("0R1") == pytest.approx(0.1)
    assert parse_number("1meg") == pytest.approx(1e6)
    assert parse_number("1M") == pytest.approx(1e-3)  # SPICE: M is milli
    assert parse_number("10uF") == pytest.approx(10e-6)
    assert parse_number("2mil") == pytest.approx(5.08e-5)
    assert parse_number("abc") is None
    assert parse_number(format_number(1.0 / 3.0)) == pytest.approx(1.0 / 3.0)


def test_evaluate_expressions_and_lazy_params():
    assert evaluate("{a*2+max(1,b)}", {"a": "3", "b": 5}) == pytest.approx(11)
    assert evaluate("a>1 ? 10 : 20", {"a": 2}) == 10
    assert evaluate("'sqrt(x)*1k'", {"x": "4"}) == pytest.approx(2000)
    assert evaluate("y", {"y": "x/2", "x": "10"}) == pytest.approx(5)
    with pytest.raises(ExprError):
        evaluate("p", {"p": "q", "q": "p"})  # cycle
    with pytest.raises(ExprError):
        evaluate("__import__('os')", {})


# ------------------------------------------------------------------ design IR


def test_dual_fan_parses_cleanly_and_round_trips():
    d = _dual_fan()
    s = d.summary()
    assert s["top_level_parts"] == 50
    assert s["meas"] == 51
    assert s["errors"] == 0 and s["warnings"] == 0
    again = parse_spice_design("rt.cir", {"rt.cir": d.to_spice()})
    s2 = again.summary()
    for key in ("top_level_parts", "subckts", "models", "params", "nets", "meas", "element_kinds"):
        assert s2[key] == s[key], key
    # JSON form round-trips too (it is what project files store).
    assert Design.from_dict(d.to_dict()).to_dict() == d.to_dict()


def test_includes_and_subckts_are_inlined():
    d = parse_spice_design("buck_opamp.cir", _fixture_bundle())
    s = d.summary()
    assert s["errors"] == 0
    assert s["subckts"] == 3 and s["top_level_parts"] == 7
    assert d.element("XA") is not None and d.subckt(d.element("XA").model) is not None


def test_control_block_and_missing_include_are_reported():
    deck = "* t\n.include missing.lib\nR1 a 0 1k\nV1 a 0 1\n.control\nrun\n.endc\n.op\n.end\n"
    d = parse_spice_design("t.cir", {"t.cir": deck})
    msgs = " ".join(i.message for i in d.report)
    assert "missing.lib" in msgs
    assert ".control" in msgs
    assert d.element("R1") is not None


def test_element_node_counts_for_controlled_sources():
    deck = """* t
V1 in 0 1
E1 o1 0 in 0 2
G1 o2 0 in 0 1m
F1 o3 0 V1 3
H1 o4 0 V1 10
B1 o5 0 V=v(in)*2
Q1 c b e npn1
M1 d g s s nm1 W=1u L=1u
.model npn1 npn
.model nm1 nmos
R1 o1 0 1k
.op
.end
"""
    d = parse_spice_design("t.cir", {"t.cir": deck})
    nodes = {e.ref: e.nodes for e in d.elements}
    assert nodes["E1"] == ["o1", "0", "in", "0"]
    assert nodes["G1"] == ["o2", "0", "in", "0"]
    assert nodes["F1"] == ["o3", "0"]
    assert nodes["H1"] == ["o4", "0"]
    assert nodes["B1"] == ["o5", "0"]
    assert nodes["Q1"] == ["c", "b", "e"]
    assert nodes["M1"] == ["d", "g", "s", "s"]


def test_kicad_netlist_keeps_pin_names():
    d = parse_kicad_design("amp.net", KICAD_AMP)
    u1 = d.element("XU1")
    assert u1 is not None and u1.model == "OPA172"
    assert u1.pin_names == ["OUT", "-", "+", "V-", "V+"]
    assert d.element("C1").nodes == ["MID", "0"]  # GND -> 0


@needs_ngspice
def test_ir_and_flattened_decks_simulate_identically():
    """Original deck, IR round trip and fully flattened deck give the same .meas results."""
    src = (DESIGNS / "dual_fan_frontend_ac.cir").read_text(encoding="utf-8")
    d = parse_spice_design("fe.cir", {"fe.cir": src})
    flat = flatten(d, lambda inst, sub, path: True)
    runs = {}
    for name, text in (("orig", src), ("rt", d.to_spice()), ("flat", flat_deck(d, flat))):
        runs[name] = run_deck(f"{name}.cir", {f"{name}.cir": text})["measurements"]
    assert runs["orig"], "deck produced no measurements"
    for key, ref in runs["orig"].items():
        assert ref is not None, key
        for name in ("rt", "flat"):
            assert runs[name][key] == pytest.approx(ref, rel=1e-4), (name, key)


@needs_ngspice
def test_flattened_fixture_runs():
    d = parse_spice_design("buck_opamp.cir", _fixture_bundle())
    flat = flatten(d, lambda inst, sub, path: True)
    orig = run_deck("buck_opamp.cir", _fixture_bundle())["measurements"]
    got = run_deck("flat.cir", {"flat.cir": flat_deck(d, flat)})["measurements"]
    for key, ref in orig.items():
        if ref is not None:
            assert got[key] == pytest.approx(ref, rel=1e-3, abs=1e-9), key


# ------------------------------------------------------------------- pin maps


def test_every_pin_map_targets_a_real_tile_pin():
    for part_id, pm in TILE_PIN_MAPS.items():
        tile = TILE_LIBRARY[part_id]
        pins = set(tile.pins)
        for ch in range(max(1, len(pm.channels))):
            for fn in pm.functions(ch):
                if fn.target[0] == "pin":
                    assert fn.target[1] in pins, (part_id, fn.name)
    assert set(pin_maps_catalog()) == set(TILE_PIN_MAPS)


def test_map_pins_by_alias_and_position():
    a = map_pins("OPA172_OPAMP", ["OUT", "-", "+", "V-", "V+"])
    assert a.functions == ["OUT", "IN_NEG", "IN_POS", "V-", "V+"]
    b = map_pins("OPA172_OPAMP", ["1", "2", "3", "4", "5"])  # SPICE macro order: inp inn V+ V- out
    assert b.functions == ["IN_POS", "IN_NEG", "V+", "V-", "OUT"]
    assert b.method == "positional"


def test_match_tile_by_name_and_value():
    assert match_tile(kind="X", name="OPA172") == "OPA172_OPAMP"
    assert match_tile(kind="X", name="lm358") in TILE_LIBRARY
    assert match_tile(kind="X", name="totally_unknown_chip") is None


def test_guess_rail_voltage():
    assert guess_rail_voltage("v3v3") == pytest.approx(3.3)
    assert guess_rail_voltage("+5V") == pytest.approx(5)
    assert guess_rail_voltage("vin24") == pytest.approx(24)
    assert guess_rail_voltage("sig") is None


# ------------------------------------------------------- mapping and placement


def test_dual_fan_classification():
    m = map_design(_dual_fan())
    c = m.counts()
    assert c["TILE"] == 16
    # no catalog tile: the two LDOs, two fan drivers and the level shifter are skipped with a warning
    assert c["SKIPPED"] == 5 and c["BLANK"] == 0
    assert {p.ref for p in m.parts if p.cls == "SKIPPED"} == {"XLDO1", "XLDO3", "XDRV1", "XDRV2", "XLS"}
    assert any(i.severity == "warning" and "skipped" in i.message.lower() for i in m.issues)
    # the per-part Blank tile option reserves a bay instead
    b = map_design(_dual_fan(), overrides={"XLS": "BLANK"})
    assert b.part("XLS").cls == "BLANK" and b.part("XLS").bays == 1 and m.part("XLS").bays == 0  # type: ignore[union-attr]
    assert c["PARASITIC"] > 0 and c["ABSORBED"] > 0
    assert not [i for i in m.issues if i.severity == "error"]
    kinds = {n.kind for n in m.nets.values()}
    assert {"ground", "rail", "power", "signal"} <= kinds
    rails = {k: n.voltage for k, n in m.nets.items() if n.kind == "rail"}
    assert rails.get("v3v3") == pytest.approx(3.3)
    assert rails.get("v1v8") == pytest.approx(1.8)


def test_overrides_change_part_class():
    d = _dual_fan()
    m0 = map_design(d)
    tile = next(p for p in m0.parts if p.cls == "TILE")
    m1 = map_design(d, overrides={tile.ref: "SIM_ONLY"})
    p1 = m1.part(tile.ref)
    assert p1.cls == "SIM_ONLY" and p1.override


@pytest.mark.parametrize("profile", ["tessera-24", "rev1"])
def test_dual_fan_places_routes_and_passes_erc(profile):
    m = map_design(_dual_fan())
    spec = build_board_spec(profile)
    pl = place_parts(m, spec)
    assert pl.tiles
    if profile == "tessera-24":
        assert len(pl.tiles) >= 16
    else:
        assert pl.unplaced, "8 bays cannot hold the whole dual-fan design"
    bench = VirtualBench(spec)
    res = apply_placement(bench, pl)
    assert res["routing"]["success"], res["routing"]["failed"]
    assert res["erc"]["passed"], res["erc"]["errors"]
    assert Placement.from_dict(pl.to_dict()).to_dict() == pl.to_dict()


def test_kicad_design_auto_wires_on_both_profiles():
    m = map_design(parse_kicad_design("amp.net", KICAD_AMP))
    assert m.part("XU1").tile == "OPA172_OPAMP"
    assert m.nets["+5v"].kind == "rail" and m.nets["+5v"].voltage == pytest.approx(5)
    for profile in ("rev1", "tessera-24"):
        spec = build_board_spec(profile)
        pl = place_parts(m, spec)
        assert set(pl.sites) == {"XU1", "R1", "C1"}
        res = apply_placement(VirtualBench(spec), pl)
        assert res["routing"]["success"] and res["erc"]["passed"]


@pytest.mark.skipif(os.environ.get("TESSERA_SLOW_SPICE") != "1", reason="~6 min; set TESSERA_SLOW_SPICE=1")
@needs_ngspice
def test_dual_fan_ir_round_trip_simulates_identically():
    src = (DESIGNS / "dual_fan_demo.cir").read_text(encoding="utf-8")
    d = parse_spice_design("df.cir", {"df.cir": src})
    orig = run_deck("orig.cir", {"orig.cir": src})["measurements"]
    rt = run_deck("rt.cir", {"rt.cir": d.to_spice()})["measurements"]
    for key, ref in orig.items():
        if ref is None:
            assert rt[key] is None, key
        else:
            assert rt[key] == pytest.approx(ref, rel=1e-6, abs=1e-12), key
