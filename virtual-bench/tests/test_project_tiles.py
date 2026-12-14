"""ADR-003 in the twin: loop-local passives, project tiles and passive tiles (issue #65)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from virtual_bench.design_ir import parse_spice_design
from virtual_bench.design_map import map_design
from dual_fan_ref import overrides_for
from virtual_bench.loop_local import find_loop_groups, matrix_sensitive
from virtual_bench.placer import place_parts
from virtual_bench.project_tiles import (
    build_sheet,
    build_sheet_markdown,
    check_project_tile,
    loop_gains,
    planned_tile_id,
    project_tile_def,
    register_project_tile,
    set_pin_labels,
    set_records,
)
from virtual_bench.bench_api import VirtualBench
from virtual_bench.spec import TILE_LIBRARY, PinDef, TileDef, build_board_spec

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DUAL_FAN = Path(__file__).resolve().parents[2] / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"


def _map(path: Path):
    return map_design(parse_spice_design(path.name, {path.name: path.read_text(encoding="utf-8")}), overrides=overrides_for(path))


@pytest.fixture(scope="module")
def dual_fan():
    return _map(DUAL_FAN)


@pytest.fixture(autouse=True)
def _no_records():
    set_records([])
    yield
    set_records([])


def test_loop_groups_of_the_dual_fan(dual_fan):
    groups = {g.key: g for g in find_loop_groups(dual_fan)}
    assert set(groups) == {"XINA", "XTIA"}  # the LM358 reference buffers are followers: no loop parts
    ina = groups["XINA"]
    assert ina.amps == ["XINA.XU1", "XINA.XU2", "XINA.XU3"]
    assert ina.passives == ["XINA.RD1", "XINA.RD2", "XINA.RD3", "XINA.RD4", "XINA.RF1", "XINA.RF2", "XINA.RG"]
    assert ina.topology == "ina_3oa" and ina.base_tile == "OPA4172_QUAD" and ina.header_class == "OPAMP4"
    # the input filter (CTF between the IN+ pins) and the anti-alias filter after the output stay off the tile
    assert dict(ina.ports) == {"tcf_p": "in", "tcf_n": "in", "vref_ina": "ref", "temp_amp": "out"}
    assert set(ina.internal_nets) == {"xina.n1m", "xina.n2m", "xina.s1p", "xina.s1n", "xina.dp", "xina.dm"}
    assert ina.pins["temp_amp"] == 6  # outputs take the HV_ABUS-capable pin first
    tia = groups["XTIA"]
    assert tia.topology == "tia" and tia.passives == ["XTIA.Cf", "XTIA.Rf"] and tia.base_tile == "OPA172_OPAMP"


def test_two_stage_loops_are_non_inverting():
    dm = _map(FIXTURES / "two_stage_buck.cir")
    groups = {g.key: g for g in find_loop_groups(dm)}
    assert {k: (g.topology, g.passives) for k, g in groups.items()} == {
        "XU1": ("non_inverting", ["R1F", "R1G"]), "XU2": ("non_inverting", ["R2F", "R2G"])}
    # RLP/CLP between the stages are a filter, not loop parts
    assert not {"RLP", "CLP"} & {r for g in groups.values() for r in g.passives}


def test_dividers_are_matrix_sensitive(dual_fan):
    loop = {r for g in find_loop_groups(dual_fan) for r in g.passives}
    sens = matrix_sensitive(dual_fan, [p.ref for p in dual_fan.parts], loop)
    assert sens == {"XREF.R1": "xref.vcmd", "XREF.R3": "xref.vrefd", "XREF.R4": "xref.vrefd"}


def test_gains_build_sheet_and_check(dual_fan):
    ina = next(g for g in find_loop_groups(dual_fan) if g.key == "XINA")
    gains = {(x["from"], x["to"]): x["gain"] for x in loop_gains(dual_fan, ina)}
    g_ideal = 1 + 2 * 49.9e3 / 150
    assert gains[("IN+", "OUT")] == pytest.approx(g_ideal, rel=1e-3)
    assert gains[("IN-", "OUT")] == pytest.approx(-g_ideal, rel=1e-3)
    assert gains[("REF", "OUT")] == pytest.approx(1.0, rel=1e-3)
    sheet = build_sheet(dual_fan, ina)
    assert {p["name"] for p in sheet["pins"].values()} == {"IN+", "IN-", "REF", "OUT"}
    assert next(p for p in sheet["parts"] if p["ref"] == "XINA.RD1")["tolerance"] == 0.001  # matched set
    md = build_sheet_markdown("dual_fan_demo", [sheet])
    assert "XINA.RG" in md and "OPA4172_QUAD" in md

    unregistered = check_project_tile(dual_fan, ina, None)
    assert not unregistered["ok"] and "not registered" in unregistered["problems"][0]
    good = register_project_tile(dual_fan, ina, when="2026-12-11T00:00:00Z")
    assert good.id.startswith("PRJ-") and check_project_tile(dual_fan, ina, good)["ok"]
    bad = register_project_tile(dual_fan, ina, values={"XINA.RG": 330.0}, when="2026-12-11T00:00:01Z")
    res = check_project_tile(dual_fan, ina, bad)
    assert not res["ok"] and bad.id != good.id
    assert any("XINA.RG was built as 330" in m for m in res["problems"])
    assert check_project_tile(dual_fan, ina, good, id_read="PRJ-000000")["ok"] is False


def test_project_tile_def_is_one_tile(dual_fan):
    ina = next(g for g in find_loop_groups(dual_fan) if g.key == "XINA")
    planned = project_tile_def(dual_fan, ina)
    assert planned.part_id == planned_tile_id("XINA") and planned.project_tile == "planned"
    assert TILE_LIBRARY[planned.part_id] is planned
    assert {p.name for p in planned.pins.values() if p.role != "NC"} == {"IN+", "IN-", "REF", "OUT"}
    assert planned.power_pads == ("VPOS", "VNEG", "GND") and planned.height_mm > 6.0
    again = TileDef.from_dict(planned.to_dict())
    assert again.project_tile == "planned" and again.header_class == "OPAMP4"


def test_placer_seats_loops_and_passive_tiles(dual_fan):
    spec = build_board_spec("tessera-24")
    refs = [p.ref for p in dual_fan.parts if p.cls in ("TILE", "PASSIVE", "BLANK")
            and (p.top_ref in ("XINA", "XTIA", "XREF") or p.ref in ("RTF1", "RTF2", "CTF"))]
    pl = place_parts(dual_fan, spec, refs)
    assert not pl.unplaced
    ina = pl.project_tiles["XINA"]
    assert ina["status"] == "planned" and pl.tiles[ina["bay"]] == planned_tile_id("XINA")
    assert all(pl.sites[r]["type"] == "loop" and pl.sites[r]["bay"] == ina["bay"] for r in ina["passives"])
    # no internal loop node is routed: only the tile's four pins reach the matrix
    routed = {n["design_net"] for n in pl.nets}
    assert not routed & {"xina.n1m", "xina.n2m", "xina.s1p", "xina.s1n", "xina.dp", "xina.dm"}
    assert {"tcf_p", "tcf_n", "vref_ina"} <= routed
    # the two reference dividers each sit on a PT-S4 with their caps; the divider tap stays on the tile
    s4 = {pl.sites[r]["bay"] for r in ("XREF.R1", "XREF.R2", "XREF.C1")}
    assert len(s4) == 1 and pl.tiles[s4.pop()] == "PT_S4"
    assert pl.sites["XREF.R2"]["pins"] == [6, 0]  # M to the GND pad
    # the dividers' top ends take 3.3 V from the bay's VPOS pad, not over ~130 Ohm of matrix switches
    # (that route read the INA reference 1 % low)
    for top in ("XREF.R1", "XREF.R3"):
        site = pl.sites[top]
        assert site["jumper"] == "VPOS" and 0 in site["pins"] and 6 in site["pins"], top
        assert pl.rails[site["bay"]]["VPOS"] == 3.3
    assert "v3v3" not in routed
    assert "PASSIVE_RC_PAIR" not in pl.tiles.values()


def test_loop_local_off_warns_for_every_loop_part(dual_fan):
    spec = build_board_spec("tessera-24")
    refs = [p.ref for p in dual_fan.parts if p.top_ref in ("XINA",)]
    pl = place_parts(dual_fan, spec, refs, loop_local=False)
    assert not pl.project_tiles
    warned = {i.where for i in pl.issues if i.message.startswith("LOOP_PASSIVE_ROUTED")}
    assert warned == {"XINA.RD1", "XINA.RD2", "XINA.RD3", "XINA.RD4", "XINA.RF1", "XINA.RF2", "XINA.RG"}


def test_registered_record_replaces_the_planned_tile(dual_fan):
    spec = build_board_spec("tessera-24")
    tia = next(g for g in find_loop_groups(dual_fan) if g.key == "XTIA")
    rec = register_project_tile(dual_fan, tia, height_mm=14.0, when="2026-12-11T00:00:02Z")
    set_records([rec])
    project_tile_def(dual_fan, tia, rec)
    pl = place_parts(dual_fan, spec, ["XTIA.XU4", "XTIA.Rf", "XTIA.Cf"])
    assert pl.project_tiles["XTIA"]["part_id"] == rec.id and pl.project_tiles["XTIA"]["status"] == "registered"
    assert TILE_LIBRARY[rec.id].height_mm == 14.0


def test_pin_labels_on_records_and_the_bench(dual_fan):
    """Pin labels are display only: the record keeps its ID and gains, the TileDef keeps its
    canonical pin names, and the bench's per-design aliases sit on top of both."""
    tia = next(g for g in find_loop_groups(dual_fan) if g.key == "XTIA")
    rec = register_project_tile(dual_fan, tia, when="2026-12-11T00:00:03Z")
    out_pin = next(k for k, v in rec.pins.items() if v["name"] == "OUT")
    expected = [dict(e) for e in rec.expected]
    set_pin_labels(rec, {out_pin: " Photo  V "})
    assert rec.pins[out_pin]["label"] == "Photo V" and rec.expected == expected
    with pytest.raises(ValueError):
        set_pin_labels(rec, {next(str(n) for n in range(1, 9) if str(n) not in rec.pins): "x"})
    with pytest.raises(ValueError):
        set_pin_labels(rec, {out_pin: "y" * 30})
    assert rec.to_dict()["pins"][out_pin]["label"] == "Photo V"
    set_records([rec])
    tdef = project_tile_def(dual_fan, tia, rec)
    pin = tdef.pins[int(out_pin)]
    assert pin.name == "OUT" and pin.label == "Photo V"
    assert PinDef.from_dict(pin.to_dict()).label == "Photo V"
    assert check_project_tile(dual_fan, tia, rec)["ok"]

    bench = VirtualBench(build_board_spec("tessera-24"))
    bench.place_tile("A0", rec.id)
    assert bench.pin_label("A0", int(out_pin)) == "Photo V"  # the tile's own label
    bench.set_pin_label("A0", int(out_pin), "Detector")
    assert bench.pin_label("A0", int(out_pin)) == "Detector"  # the design alias wins
    assert bench.get_state()["pin_labels"] == {"A0": {out_pin: "Detector"}}
    bench.set_pin_label("A0", int(out_pin), "")
    assert bench.pin_label("A0", int(out_pin)) == "Photo V"
    set_pin_labels(rec, {out_pin: ""})
    assert "label" not in rec.pins[out_pin]


@pytest.mark.skipif(os.environ.get("TESSERA_SLOW_SPICE") != "1", reason="~7 min; set TESSERA_SLOW_SPICE=1")
def test_dual_fan_ina_reads_within_1pct_on_the_board(dual_fan):
    """ADR-003 exit criterion: with the reference dividers on the bay's VPOS pad, every INA reading
    on the board is within 1 % of the whole design (segment 1 read -1.2 % over a 130 Ohm route)."""
    from virtual_bench.partitioner import partition_design
    from virtual_bench.subcct_eval import evaluate_partition

    spec = build_board_spec("tessera-24")
    part = partition_design(dual_fan, spec)
    sc = next(s for s in part.subccts if any(r.startswith("XINA") for r in s.refs))
    ev = evaluate_partition(dual_fan, spec, part, subccts=[sc.index], modes=("matrix",))
    rows = {r["label"]: r for r in ev["subccts"][0]["rows"]}
    for label in ("temp_s1", "temp_s2", "temp_s4", "code_t_s1", "code_t_s4"):
        assert abs(rows[label]["delta_pct"]) < 1.0, rows[label]
