"""Large Sub-CCT decks: the dual-fan S2 regression of 2026-12-13.

Δ audit by Sub-CCT could not evaluate the dual-fan S2 on main:
1. its board deck measured every rated switch current with ``par('...')`` (98 calls plus the
   design's own 7), and ngspice stops at the 101st ("More than 99 function calls to par()");
2. its isolated deck (2.5 MB with the replayed waveforms) hit the 2 MB cap meant for user uploads;
3. the card then said "Every metric within 2 %." next to "No Sub-CCT run finished."

The slow dual-fan test (TESSERA_SLOW_SPICE=1) catches 1 and 2 but CI skips it, so these are fast.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from virtual_bench import subcct_eval
from virtual_bench.deck_runner import (
    MAX_FILE_BYTES,
    MAX_PAR_CALLS,
    DeckRejected,
    DeckRunError,
    analyse_deck,
    run_deck,
    validate_bundle,
)
from virtual_bench.subcct_deck import SWITCH_PROBE_NODE, build_subcct_deck
from virtual_bench.subcct_eval import evaluate_partition

sys.path.insert(0, str(Path(__file__).resolve().parent))
from golden_circuits import BY_NAME, _setup  # noqa: E402
from test_subcct_deck import _dual_fan, needs_ngspice  # noqa: E402


def _design_par_calls(dmap) -> int:
    return sum(d.text.lower().count("par(") for d in dmap.design.directives if d.keyword in (".meas", ".measure"))


# ----------------------------------------------------------------------------- 1: par() limit

#: S2 had 49 rated switch branches (105 par() calls) when this broke. Returning its three filter caps
#: on a PT-G4's GND pad instead of the RC banks (placer step 4) took the 4 GND_RETURN branches off
#: the matrix: 45 branches, 97 calls. Within a few branches of the limit is still the case these
#: tests guard; 150 probes past the limit are checked on their own below.
_NEAR_PAR_LIMIT = MAX_PAR_CALLS - 10


def test_board_decks_measure_switch_currents_without_par():
    """Switch-current probes are B-source nodes, so a Sub-CCT adds no par() call however many
    rated switch branches it routes through (S2 has about 50)."""
    dmap, spec, part = _dual_fan()
    own = _design_par_calls(dmap)
    probed = 0
    for sc in part.subccts:
        deck = build_subcct_deck(dmap, spec, sc, mode="matrix")
        info = analyse_deck("s.cir", {"s.cir": deck.text})
        assert info.par_count <= own <= MAX_PAR_CALLS, sc.name
        lines = deck.text.splitlines()
        for e in deck.stress:
            node = e["node"]
            assert node.startswith(SWITCH_PROBE_NODE)
            assert any(ln.lower().startswith(f"b{node} {node} 0 v=abs(") for ln in lines)
            assert f".meas tran {e['meas']} MAX v({e['peak_node']})" in lines
            assert f".meas tran {e['meas_rms']} RMS v({node})" in lines
        probed += len(deck.stress)
    # as two par() calls per branch, ngspice would stop at (or within a few branches of) its limit
    assert 2 * probed + own > _NEAR_PAR_LIMIT


@needs_ngspice
def test_more_probes_than_ngspice_allows_par_calls_still_run():
    """150 measured expressions: fine as B-source nodes, refused (not crashed) as par()."""
    n = 150
    head = ["* many probes", "V1 a 0 SIN(0 1 1k)", "R1 a 0 1k"]
    nodes = [f"B{SWITCH_PROBE_NODE}{i} {SWITCH_PROBE_NODE}{i} 0 V=abs(v(a)/{i + 1}k)" for i in range(n)]
    meas = [f".meas tran isw{i} MAX v({SWITCH_PROBE_NODE}{i})" for i in range(n)]
    res = run_deck("p.cir", {"p.cir": "\n".join(head + nodes + [".tran 10u 1m"] + meas + [".end"]) + "\n"})
    assert res["measurements"]["isw0"] == pytest.approx(1e-3, rel=1e-2)
    assert res["measurements"][f"isw{n - 1}"] == pytest.approx(1e-3 / n, rel=1e-2)
    par = [f".meas tran m{i} MAX par('abs(v(a))/{i + 1}')" for i in range(MAX_PAR_CALLS + 1)]
    with pytest.raises(DeckRejected, match="B-source"):
        run_deck("q.cir", {"q.cir": "\n".join(head + [".tran 10u 1m"] + par + [".end"]) + "\n"})


@needs_ngspice
def test_dual_fan_s2_board_deck_measures_every_switch_current():
    """The S2 board deck runs (no par() stop) and every switch current comes back as a number."""
    dmap, spec, part = _dual_fan()
    sc = max(part.subccts, key=lambda s: len(build_subcct_deck(dmap, spec, s, mode="matrix").stress))
    deck = build_subcct_deck(dmap, spec, sc, mode="matrix", analyses=[".tran 100n 20u 0 100n"])
    assert len(deck.stress) * 2 + _design_par_calls(dmap) > _NEAR_PAR_LIMIT  # par() would stop at or near its limit
    res = run_deck(f"{sc.name}_matrix.cir", {f"{sc.name}_matrix.cir": deck.text}, internal=True)
    for e in deck.stress:
        for key in ("meas", "meas_rms"):
            v = res["measurements"].get(e[key])
            assert v is not None and v >= 0, (e[key], res.get("meas_errors", {}).get(e[key]))


# ----------------------------------------------------------------------------- 2: size cap


def test_upload_cap_applies_to_uploads_not_to_decks_tessera_writes():
    big = "* big deck\nR1 a 0 1k\nV1 a 0 DC 1\n" + ("* replayed waveform padding\n" * (MAX_FILE_BYTES // 25)) + ".op\n.end\n"
    assert len(big.encode()) > MAX_FILE_BYTES
    with pytest.raises(DeckRejected, match="limit"):
        validate_bundle("big.cir", {"big.cir": big})
    validate_bundle("big.cir", {"big.cir": big}, internal=True)
    with pytest.raises(DeckRejected, match="control"):  # every other sandbox rule still holds
        validate_bundle("big.cir", {"big.cir": big.replace(".op", ".control\nshell ls\n.endc\n.op")}, internal=True)


# ----------------------------------------------------------------------------- 3: failed run


@needs_ngspice
@pytest.mark.parametrize("failing", [("matrix",), ("ideal", "matrix")])
def test_a_run_that_does_not_finish_is_a_fail_row(monkeypatch, failing):
    dmap, spec, part = _setup(BY_NAME["rc_lowpass"], "rev1")
    real = subcct_eval.run_deck

    def fake(main_name, files, **kw):
        if any(main_name.endswith(f"_{m}.cir") for m in failing):
            raise DeckRunError("ngspice stopped: ERROR: More than 99 function calls to par()")
        return real(main_name, files, **kw)

    monkeypatch.setattr(subcct_eval, "run_deck", fake)
    sc = evaluate_partition(dmap, spec, part)["subccts"][0]
    assert sc["verdict"] == "FAIL"
    runs = {r["id"]: r for r in sc["rows"] if r["kind"] == "run"}
    assert set(runs) == {f"run:{m}" for m in failing}
    assert all(r["verdict"] == "FAIL" and "par()" in r["note"] for r in runs.values())
    assert "Board run" in {r["label"] for r in runs.values()}
    # Nothing on the card may read as a pass without a board value.
    assert not [r for r in sc["rows"] if r["verdict"] == "PASS"]
