"""Stage-4 import (ADR-002 §6, issue #46): per-Sub-CCT placement, routing and back-annotated decks."""

from __future__ import annotations

from pathlib import Path

import pytest

from virtual_bench.bench_api import VirtualBench
from virtual_bench.deck_runner import run_deck
from virtual_bench.design_ir import parse_spice_design
from virtual_bench.design_map import map_design
from dual_fan_ref import overrides_for
from virtual_bench.partitioner import partition_design
from virtual_bench.placer import apply_placement
from virtual_bench.spec import build_board_spec
from virtual_bench.spice_sim import _ensure_ngspice
from virtual_bench.subcct_deck import build_subcct_deck, subcct_placement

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


def _setup(name: str, profile: str):
    path = FIXTURES / name if not name.startswith("/") else Path(name)
    dmap = map_design(parse_spice_design(path.name, {path.name: path.read_text(encoding="utf-8")}), overrides=overrides_for(path))
    spec = build_board_spec(profile)
    return dmap, spec, partition_design(dmap, spec, loop_local=_MATRIX_LOOPS.get(path.name, True))


@pytest.mark.parametrize("fixture", ["two_stage_buck.cir", "sensor_mcu_adc.cir"])
def test_each_subcct_loads_like_a_preset(fixture):
    dmap, spec, part = _setup(fixture, "rev1")
    assert len(part.subccts) == 2
    for sc in part.subccts:
        sc.placement = None  # as after a project reload
        pl = subcct_placement(dmap, spec, sc)
        assert not pl.unplaced
        res = apply_placement(VirtualBench(spec), pl)
        assert res["routing"]["success"], res["routing"]["failed"]
        assert res["erc"]["passed"], res["erc"]["errors"]


def test_matrix_deck_wires_pins_through_the_back_annotated_board():
    dmap, spec, part = _setup("two_stage_buck.cir", "rev1")
    s2 = part.subcct(2)
    ideal = build_subcct_deck(dmap, spec, s2, mode="ideal", stimuli={"s1": "SIN(0.2 0.1 2k)"})
    matrix = build_subcct_deck(dmap, spec, s2, mode="matrix", stimuli={"s1": "SIN(0.2 0.1 2k)"})
    assert "XMATRIX" in matrix.text and ".subckt tessera_board_interconnect" in matrix.text
    assert "XMATRIX" not in ideal.text
    # the boundary source sits behind the AWG's 50 Ohm in matrix mode
    assert matrix.sources[0]["tap"].startswith("AWG") and "R_BND_s1" in matrix.text
    assert ideal.sources[0]["node"] == "s1"
    assert matrix.routing and matrix.routing["success"] and matrix.erc and matrix.erc["passed"]
    # measurements on nodes outside S2 are left out and say why
    assert "v5_avg" not in matrix.meas and any("v5_avg" in d for d in matrix.dropped)


@needs_ngspice
@pytest.mark.parametrize("fixture", ["two_stage_buck.cir", "sensor_mcu_adc.cir"])
def test_subcct_decks_run_in_ngspice(fixture):
    dmap, spec, part = _setup(fixture, "rev1")
    for sc in part.subccts:
        for mode in ("ideal", "matrix"):
            deck = build_subcct_deck(dmap, spec, sc, mode=mode)
            res = run_deck("s.cir", {"s.cir": deck.text})
            got = {k: v for k, v in res["measurements"].items() if v is not None}
            assert got, (sc.name, mode, deck.meas)


@needs_ngspice
def test_two_stage_replayed_input_matches_the_whole_design():
    """Stage 2 alone, driven with what stage 1 produces, gives the whole design's output."""
    dmap, spec, part = _setup("two_stage_buck.cir", "rev1")
    whole = run_deck("w.cir", {"w.cir": (FIXTURES / "two_stage_buck.cir").read_text(encoding="utf-8")})["measurements"]
    s2 = part.subcct(2)
    # stage 1 is a gain-2 non-inverting amp of SIN(0.1 0.05 2k)
    deck = build_subcct_deck(dmap, spec, s2, mode="ideal", stimuli={"s1": "SIN(0.2 0.1 2k)"})
    got = run_deck("s.cir", {"s.cir": deck.text})["measurements"]
    assert got["out_pp"] == pytest.approx(whole["out_pp"], rel=0.02)
    assert got["out_avg"] == pytest.approx(whole["out_avg"], rel=0.02)
    matrix = build_subcct_deck(dmap, spec, s2, mode="matrix", stimuli={"s1": "SIN(0.2 0.1 2k)"})
    got_m = run_deck("m.cir", {"m.cir": matrix.text})["measurements"]
    # the CH446Q path changes the result a little, not a lot
    assert got_m["out_pp"] == pytest.approx(whole["out_pp"], rel=0.05)


@needs_ngspice
def test_dual_fan_subcct_decks_start_up():
    dmap, spec, part = _setup(str(DUAL_FAN), "tessera-24")
    assert part.feasible
    for sc in part.subccts:
        deck = build_subcct_deck(dmap, spec, sc, mode="matrix", analyses=[".tran 100n 1m 0 100n"], keep_meas=False)
        res = run_deck("s.cir", {"s.cir": deck.text})
        assert res["results"], sc.name


def _dual_fan():
    dmap = map_design(parse_spice_design(DUAL_FAN.name, {DUAL_FAN.name: DUAL_FAN.read_text(encoding="utf-8")}), overrides=overrides_for(DUAL_FAN))
    spec = build_board_spec("tessera-24")
    return dmap, spec, partition_design(dmap, spec)


def _nodes(text: str, name: str):
    line = next(ln for ln in text.splitlines() if ln.split() and ln.split()[0] == name)
    return line.split()[1:3]


def test_inductor_dcr_ends_on_the_inductor_tile_pin():
    """Issue #66: the 12 V buck's DCR must end where its output caps sit (the inductor carrier's
    output pin), not on the E-load node, or the ripple current skips the caps on the board."""
    dmap, spec, part = _dual_fan()
    sc = next(s for s in part.subccts if "XB12.L1" in s.refs)
    deck = build_subcct_deck(dmap, spec, sc, mode="matrix")
    _lx, outer = _nodes(deck.text, "R.XB12.RL1")
    cap, _ = _nodes(deck.text, "C.XB12.Co1")
    bulk, _ = _nodes(deck.text, "CFB2")
    assert outer == cap == bulk
    assert outer != deck.probe["v12"]  # the E-load / measurement node is across the board
    ideal = build_subcct_deck(dmap, spec, sc, mode="ideal")
    assert _nodes(ideal.text, "R.XB12.RL1")[1] == _nodes(ideal.text, "C.XB12.Co1")[0] == "v12"


_S2_CAPS = ("CAA1", "CAA2", "CAA3")  # 100 nF filter caps to ground: temp_out, light_out, imon


def test_filter_caps_return_on_the_bay_gnd_pad():
    """Placer step 4: S2's three filter caps leave the RC banks for a PT-G4 in a free analog bay, so
    their return current takes the bay GND pad, not one shared GND_RETURN lane (that lane let the
    imon cap's current step temp_out by 0.5 mV)."""
    dmap, spec, part = _dual_fan()
    sc = next(s for s in part.subccts if "CAA1" in s.refs)
    pl = sc.placement
    sites = [pl.sites[r] for r in _S2_CAPS]
    assert {s["part_id"] for s in sites} == {"PT_G4"} and len({s["bay"] for s in sites}) == 1
    assert sorted(s["position"] for s in sites) == [1, 2, 3]  # one tile, filled before another opens
    assert all(s["pins"][1] == 0 for s in sites)  # the grounded end is the pad, not a bay pin
    assert pl.tiles[sites[0]["bay"]] == "PT_G4" and pl.rails[sites[0]["bay"]]["GND"] == 0.0
    assert not [n for n in pl.nets if n["name"] == "GND_RETURN"]
    deck = build_subcct_deck(dmap, spec, sc, mode="matrix")
    for r in _S2_CAPS:
        sig, gnd = _nodes(deck.text, r)
        assert gnd == "0" and sig.startswith(f"m_{sites[0]['bay'].lower()}_p"), (r, sig, gnd)


def test_filter_caps_fall_back_to_the_rc_banks_without_a_free_bay():
    """No analog bay left after the other tiles: the caps stay on the RC banks (today's placement),
    so a Sub-CCT that fits keeps fitting; the partitioner uses the placer as its fit oracle."""
    import dataclasses

    from virtual_bench.partitioner import PLACEABLE
    from virtual_bench.placer import place_parts

    dmap, spec, part = _dual_fan()
    sc = next(s for s in part.subccts if "CAA1" in s.refs)
    g4 = sc.placement.sites["CAA1"]["bay"]
    used = set(sc.placement.tiles) | set(sc.placement.spans)
    full = dataclasses.replace(spec, bays={k: b for k, b in spec.bays.items()
                                           if b.zone != "ANALOG" or (k in used and k != g4)})
    by_ref = {p.ref: p for p in dmap.parts}
    refs = [r for r in sc.refs if by_ref[r].cls in PLACEABLE] + sc.attached
    pl = place_parts(dmap, full, refs, boundary=sc.boundary())
    assert not pl.unplaced and "PT_G4" not in pl.tiles.values()
    assert {pl.sites[r]["type"] for r in _S2_CAPS} == {"rc_bank"}
    ret = next(n for n in pl.nets if n["name"] == "GND_RETURN")
    assert sorted(e[0] for e in ret["endpoints"] if e[1] == "T2") == sorted(pl.sites[r]["rc"] for r in _S2_CAPS)


def test_matrix_decks_use_the_lumped_crossbar_delay():
    """Issue #66: no transmission lines in Sub-CCT decks (they make ngspice glitch at logic edges)."""
    dmap, spec, part = _dual_fan()
    for sc in part.subccts:
        text = build_subcct_deck(dmap, spec, sc, mode="matrix").text
        assert not any(ln.startswith("T_") for ln in text.splitlines())


def test_board_decks_keep_the_replayed_rails():
    """A replayed coupled rail (24 V input, 3.3 V LDO) holds its net in the board deck as in the
    isolated one. A local list in the matrix branch once shadowed ``rails``, so board decks fell back
    to DC bench rails (vin24 not replayed at all) while isolated decks replayed them."""
    dmap, spec, part = _dual_fan()
    sc = next(s for s in part.subccts if "XINA.RG" in s.refs)
    rails = {"v3v3": "PWL(0 0 1m 3.3)", "vin24": "PWL(0 0 1m 24)"}
    for mode in ("ideal", "matrix"):
        text = build_subcct_deck(dmap, spec, sc, mode=mode, rails=rails, analyses=[".tran 1u 1u"]).text
        src = {ln.split()[0]: ln.split(None, 3)[3] for ln in text.splitlines() if ln.startswith("V_RAIL_")}
        assert src.get("V_RAIL_v3v3") == rails["v3v3"], mode
        assert src.get("V_RAIL_vin24") == rails["vin24"], mode
