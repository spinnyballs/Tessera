"""Coupling ports: a stray coupling capacitor's far end is replayed into the Sub-CCT it couples into.

The dual-fan demo declares CPAR (0.5 pF) from fan 2's switch node (fan2_n, in S1) onto the
thermocouple lead (tc_p, in S2). Each Sub-CCT carries CPAR; without a replay its far end floats and
the Δ audit compares a circuit with no PWM coupling at all.
"""

from __future__ import annotations

import re

from test_subcct_deck import _dual_fan

from virtual_bench.partitioner import W_SIM_ONLY_PORT, W_SUBCCT, _tap_overflow
from virtual_bench.recombine import build_recombined_deck
from virtual_bench.subcct_deck import build_subcct_deck
from virtual_bench.subcct_eval import build_whole_deck


def _port(sc, net):
    return next((p for p in sc.ports if p["net"] == net), None)


def test_coupling_port_replays_the_far_end_sim_only():
    dmap, spec, part = _dual_fan()
    s1 = next(s for s in part.subccts if "XDRV2" in s.refs)
    s2 = next(s for s in part.subccts if "XINA.XU1" in s.refs)
    assert "CPAR" in s1.attached and "CPAR" in s2.attached
    p = _port(s2, "fan2_n")
    assert p is not None
    assert (p["direction"], p["kind"], p["model"], p["from"]) == ("drive", "coupling", "CPAR", [s1.index])
    assert p["tap"] is None and p["sim_only"] is True and p["weight"] == 0.0
    q = _port(s1, "tc_p")  # and the other way round: the lead's voltage moves the switch node a little
    assert q is not None and q["kind"] == "coupling" and q["from"] == [s2.index]
    # no instrument tap, no SIM-ONLY warning, no feed between boards
    for sc in (s1, s2):
        assert all(b.kind != "coupling" for b in sc.boundary())
        assert not any(t["net"] in ("fan2_n", "tc_p") and t.get("reason") == "boundary port" for t in sc.placement.taps)
    assert not any("fan2_n" in i.message or "tc_p" in i.message for i in part.issues)
    assert part.summary()["sim_only_ports"] == sum(1 for s in part.subccts for p in s.ports
                                                   if p["sim_only"] and p["kind"] != "coupling")
    # ESR / DCR / ammeters are not coupling parts
    assert {p["model"] for s in part.subccts for p in s.ports if p["kind"] == "coupling"} == {"CPAR"}


def test_coupling_ports_leave_the_partition_cost_alone():
    dmap, spec, part = _dual_fan()
    assert not any(c["net"] in ("fan2_n", "tc_p") for c in part.cut_nets)
    without = sum(c["weight"] * (len(c["subccts"]) - 1) for c in part.cut_nets) + W_SUBCCT * len(part.subccts) + sum(
        W_SIM_ONLY_PORT * _tap_overflow([p for p in s.ports if p["kind"] != "coupling"], spec) for s in part.subccts)
    assert part.cost == round(without, 3)


def test_coupling_port_gets_a_replay_source_in_both_modes():
    dmap, spec, part = _dual_fan()
    s2 = next(s for s in part.subccts if "XINA.XU1" in s.refs)
    whole = build_whole_deck(dmap, part)
    assert whole.drive_vec["fan2_n"] == "v(fan2_n)"
    for mode in ("ideal", "matrix"):
        deck = build_subcct_deck(dmap, spec, s2, mode=mode, stimuli={"fan2_n": "PWL(0 0 1u 12)"})
        lines = deck.text.splitlines()
        assert "V_BND_fan2_n fan2_n 0 PWL(0 0 1u 12)" in lines, mode
        cpar = next(ln for ln in lines if ln.split() and ln.split()[0] == "CPAR")
        assert cpar.split()[1] == "fan2_n"
        assert any(s["net"] == "fan2_n" and s["kind"] == "coupling" for s in deck.sources)


def test_recombined_deck_keeps_one_coupling_capacitor_and_no_cable():
    dmap, spec, part = _dual_fan()
    rec = build_recombined_deck(dmap, spec, part)
    cpars = [ln for ln in rec.text.splitlines() if ln.split() and ln.split()[0].upper() == "CPAR"]
    assert len(cpars) == 1
    assert "fan2_n" not in rec.nets and "tc_p" not in rec.nets
    assert rec.coupling == ["tc_p"]
    # the board that keeps CPAR exports its far end, the other board's tc_p is wired to it
    tops = {ln.split()[0]: ln.split()[1:-1] for ln in rec.text.splitlines() if re.match(r"X_S\d+ ", ln)}
    assert sum("tc_p" in nodes for nodes in tops.values()) == 2
    assert not any("fan2_n" in nodes for nodes in tops.values())
