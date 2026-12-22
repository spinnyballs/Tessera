"""Stage-6 import (ADR-002 §8, issue #48): Sub-CCTs recombined on their boards, and the design report."""

from __future__ import annotations

from pathlib import Path

import pytest

from virtual_bench.design_ir import parse_spice_design
from virtual_bench.design_map import map_design
from dual_fan_ref import overrides_for
from virtual_bench.design_report import design_report
from virtual_bench.partitioner import partition_design
from virtual_bench.recombine import build_recombined_deck, recombine
from virtual_bench.spec import build_board_spec
from virtual_bench.spice_sim import _ensure_ngspice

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
    design = parse_spice_design(path.name, {path.name: path.read_text(encoding="utf-8")})
    dmap = map_design(design, overrides=overrides_for(design.source_files[0]))
    spec = build_board_spec(profile)
    return design, dmap, spec, partition_design(dmap, spec, loop_local=_MATRIX_LOOPS.get(path.name, True))


def test_recombined_deck_wires_subccts_at_their_ports():
    _, dmap, spec, part = _setup(FIXTURES / "two_stage_buck.cir", "rev1")
    rec = build_recombined_deck(dmap, spec, part)
    # S1 hands s1 on at its scope tap, S2 takes it at its AWG tap; the AWG replay source is gone
    assert rec.ports == {1: {"s1": "m_scope_ch1", "avdd": "avdd"}, 2: {"s1": "m_awg1", "avdd": "avdd"}}
    # avdd feeds both halves: one cable, and the 5 V source stays on S1's board only
    assert rec.deduped == {2: ["VAVDD"]}
    assert "X_S1 s1 avdd tessera_subcct_s1" in rec.text and "X_S2 s1 avdd tessera_subcct_s2" in rec.text
    assert "V_BND_" not in rec.text and "R_BND_" not in rec.text
    # measurements read nodes inside the Sub-CCT that owns them
    assert ".meas tran out_pp PP v(x_s2.out)" in rec.text
    assert ".meas tran s1_pp PP v(s1)" in rec.text
    assert set(rec.meas) == {"out_pp", "out_avg", "s1_pp", "v5_avg"}


def test_off_board_model_outputs_cross_to_the_subccts_that_read_them():
    _, dmap, spec, part = _setup(DUAL_FAN, "tessera-24")
    rec = build_recombined_deck(dmap, spec, part)
    # the fan model lives in S1; its tach output is cabled to the MCU in S2
    assert "tach2" in rec.ports[1] and "tach2" in rec.ports[2]
    assert {"pwm2", "v5", "v12", "vin24", "v3v3"} <= set(rec.ports[1]) & set(rec.ports[2])
    # one 24 V bench supply model for the stack
    assert {"Bsup", "VIIN", "RSRC"} <= set(rec.deduped[2])
    assert rec.text.count("Bsup ") == 1


def test_esr_and_dcr_stay_with_their_part_when_shared_supplies_are_merged():
    """The 12 V inductor sits on S2 and its DCR touches v12, so both Sub-CCTs carry the DCR. Merging the
    shared supply parts used to keep S1's copy only, which left the inductor without its DCR."""
    _, dmap, spec, part = _setup(DUAL_FAN, "tessera-24")
    for mode in ("ideal", "matrix"):
        blocks: dict = {}
        block: dict = {}
        for ln in build_recombined_deck(dmap, spec, part, mode=mode).text.splitlines():
            if ln.startswith(".subckt tessera_subcct_s"):
                block = blocks.setdefault(ln.split()[1][-2:], {})
            elif ln and not ln.startswith(("*", ".", "+")):
                block[ln.split()[0].upper()] = ln.lower().split()[1:3]
            elif ln.startswith("* ---- boards wired"):
                break
        # each inductor's DCR and each filter capacitor's ESR is on the same board, on the part's inner node
        for board, host, series, inner in (("s1", "L.XB5.L1", "R.XB5.RL1", "xb5.lx"), ("s2", "L.XB12.L1", "R.XB12.RL1", "xb12.lx"),
                                           ("s1", "CAF", "RCAF", "cafx"), ("s2", "CAF", "RCAF", "cafx")):
            assert inner in blocks[board][host] and inner in blocks[board][series], (mode, board, host)
        assert "R.XB12.RL1" not in blocks["s1"] and "R.XB5.RL1" not in blocks["s2"]


def test_unfit_partition_cannot_be_recombined():
    # with its loops routed through the matrix (project tiles off) the dual-fan does not fit Rev-1
    design = parse_spice_design(DUAL_FAN.name, {DUAL_FAN.name: DUAL_FAN.read_text(encoding="utf-8")})
    dmap = map_design(design, overrides=overrides_for(design.source_files[0]))
    spec = build_board_spec("rev1")
    part = partition_design(dmap, spec, loop_local=False)
    assert not part.feasible
    with pytest.raises(ValueError, match="does not fit|do\\(es\\) not fit"):
        build_recombined_deck(dmap, spec, part)


def test_report_covers_every_stage():
    design, dmap, spec, part = _setup(FIXTURES / "two_stage_buck.cir", "rev1")
    md = design_report("two_stage", design, dmap, spec, part, None, None)
    assert md.startswith("# two_stage: Tessera design report")
    assert "| S1 |" in md and "| S2 |" in md and "Not evaluated yet." in md and "Not recombined yet." in md


@needs_ngspice
def test_two_stage_recombined_matches_the_whole_design():
    design, dmap, spec, part = _setup(FIXTURES / "two_stage_buck.cir", "rev1")
    rc = recombine(dmap, spec, part)
    rows = {r["label"]: r for r in rc["rows"]}
    assert set(rows) == {"out_pp", "out_avg", "s1_pp", "v5_avg"}
    for r in rows.values():
        assert r["recombined"] is not None and abs(r["delta_pct"]) < 5.0, r
    assert rc["verdict"] in ("PASS", "WARN")
    md = design_report("two_stage", design, dmap, spec, part, None, rc)
    assert "## Recombined" in md and "out_pp" in md
