"""A Markdown report of one imported design through the ADR-002 pipeline (issue #48).

Import summary, part classes, the partition (Sub-CCTs, bays per zone, boundary ports and taps),
the per-Sub-CCT Δ audit (stage 5) and the recombined run (stage 6). Everything comes from the
design workspace, so the report can be written again from a saved project.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .design_ir import Design
from .design_map import DesignMap
from .partitioner import Partition
from .spec import BoardSpec
from .uncertainty import verdict_text

__all__ = ["design_report"]


def _num(v: Optional[float]) -> str:
    if v is None:
        return "—"
    a = abs(v)
    if a != 0 and (a < 1e-3 or a >= 1e4):
        return f"{v:.4g}"
    return f"{v:.5g}"


def _pct(v: Optional[float]) -> str:
    return "—" if v is None else f"{v:+.2f} %"


def _u(r: Dict[str, Any]) -> str:
    u = r.get("uncertainty")
    return "—" if not u else f"±{u['U_pct']:.2f} %"


def _v(r: Dict[str, Any]) -> str:
    return verdict_text(r["verdict"], r.get("verdict_range"))


def _credibility(sources: Dict[str, Any], *, corners: bool, ngspice: Optional[str]) -> str:
    """One line on where U comes from (NASA-STD-7009B: say how the uncertainty was obtained)."""
    sw = sources.get("switch")
    parts = [f"ngspice {ngspice}" if ngspice else "ngspice",
             f"RELTOL {sources.get('reltol', 1e-3):g}",
             ("switch R run at its typical and hot corners" if corners else
              (f"switch R: {sw['basis']}" if sw else "no switch with corner data on the routed paths"))]
    return "Uncertainty from: " + "; ".join(parts) + "."


def _table(head: List[str], rows: List[List[str]]) -> List[str]:
    out = ["| " + " | ".join(head) + " |", "|" + "|".join(" --- " for _ in head) + "|"]
    out += ["| " + " | ".join(c.replace("|", "\\|") for c in r) + " |" for r in rows]
    return out


def design_report(name: str, design: Design, dmap: DesignMap, spec: BoardSpec, part: Optional[Partition],
                  evaluation: Optional[Dict[str, Any]], recombination: Optional[Dict[str, Any]]) -> str:
    md: List[str] = [f"# {name}: Tessera design report", ""]
    s = design.summary()
    counts = dmap.counts()
    md.append(f"Board profile **{spec.profile_id}** ({len(spec.bays)} bays: "
              + ", ".join(f"{len(spec.zone_bays(z))} {z.lower()}" for z in ("DIGITAL", "ANALOG", "POWER")) + ").")
    md.append("")
    md += ["## Import", ""]
    md.append(f"{s.get('top_level_parts', '?')} top-level parts, {s.get('subckts', '?')} subcircuits, {s.get('meas', 0)} .meas, "
              f"{len(dmap.parts)} parts after flattening, {len(dmap.nets)} nets.")
    md.append("")
    md += _table(["Class", "Parts"], [[k, str(v)] for k, v in counts.items() if v])
    errors = [i for i in dmap.issues if i.severity == "error"]
    if errors:
        md += ["", "Import errors:"] + [f"- {i.message}" for i in errors[:20]]
    md.append("")

    md += ["## Partition", ""]
    if part is None:
        md += ["Not split into Sub-CCTs yet.", ""]
    else:
        sm = part.summary()
        md.append(f"{sm['subccts']} Sub-CCT(s), {sm['boundary_nets']} boundary net(s), {sm['loops']} feedback loop(s) kept whole, "
                  f"{sm['sim_only_ports']} SIM-ONLY port(s); {'fits' if part.feasible else '**does not fit**'} the board"
                  f" ({part.method}).")
        md.append("")
        rows = []
        for sc in part.subccts:
            bays = " ".join(f"{sc.bays.get(z, 0)}/{part.budget.get(z, 0)}{z[0]}" for z in ("DIGITAL", "ANALOG", "POWER"))
            ports = ", ".join(f"{'←' if p['direction'] == 'drive' else '→' if p['direction'] == 'observe' else '↔'}"
                              f"{p['net']} ({'coupling, sim-only replay' if p['kind'] == 'coupling' else p.get('tap') or 'SIM-ONLY'})"
                              for p in sc.ports)
            rows.append([sc.name, str(len(sc.refs)), bays, "yes" if sc.fits else "no", ports or "—"])
        md += _table(["Sub-CCT", "Parts", "Bays", "Fits", "Ports (tap)"], rows)
        issues = [i for i in part.issues if i.severity != "info"]
        if issues:
            md += [""] + [f"- {i.severity.upper()}: {i.message}" for i in issues]
        md.append("")

    md += ["## Δ audit by Sub-CCT", ""]
    if not evaluation:
        md += ["Not evaluated yet.", ""]
    else:
        ev = evaluation
        md.append(f"Overall **{_v(ev)}** ({' · '.join(ev.get('analyses') or [])}; whole design "
                  f"{ev['whole']['elapsed_s']:.0f} s, total {ev['elapsed_s']:.0f} s). Isolated = the Sub-CCT as drawn with its "
                  f"boundary replayed; Board = through the routed matrix. Bands: PASS ≤ {ev['bands']['pass_pct']} %, "
                  f"WARN ≤ {ev['bands']['warn_pct']} %.")
        if ev.get("not_evaluated"):
            left = ev["not_evaluated"]
            md += ["", f"{', '.join(left)} {'was' if len(left) == 1 else 'were'} not evaluated in this run, so it cannot "
                       "pass the whole design."]
        if ev.get("decision_rule"):
            md += ["", f"Decision rule ({ev['decision_rule']['name']}): {ev['decision_rule']['text']}"]
        md.append("")
        for sc in ev["subccts"]:
            md += [f"### {sc['name']}: {_v(sc)}", ""]
            if sc.get("uncertainty"):
                md += [_credibility(sc["uncertainty"], corners=bool(sc["uncertainty"].get("corners")),
                                    ngspice=ev.get("whole", {}).get("ngspice")), ""]
            rows = [[r["label"], _num(r.get("whole")), _num(r.get("isolated")), _num(r.get("matrix")),
                     _pct(r.get("iso_delta_pct")), _pct(r.get("delta_pct")), _u(r),
                     _v(r) + (f" ({r['note']})" if r.get("note") and (r["verdict"] in ("N/A", "FAIL")
                                                                     or r.get("kind") in ("meas", "stress")) else "")]
                    for r in sc["rows"]]
            if rows:
                md += _table(["Metric", "Whole", "Isolated", "Board", "Δ isolated", "Δ board", "U (k=2)", "Verdict"], rows)
            if sc.get("notes"):
                md += [""] + [f"- {n}" for n in sc["notes"]]
            md.append("")

    md += ["## Recombined", ""]
    if not recombination:
        md += ["Not recombined yet.", ""]
    else:
        rc = recombination
        md.append(f"Every Sub-CCT on its own routed board, wired at {len(rc.get('boundary_nets', []))} boundary net(s): "
                  f"**{_v(rc)}** against the whole design ({rc.get('recombined_s', 0):.0f} s run).")
        if rc.get("uncertainty"):
            md += ["", _credibility(rc["uncertainty"], corners=False, ngspice=None)]
        md.append("")
        md += _table(["Metric", "Whole", "Recombined", "Δ", "U (k=2)", "Verdict"],
                     [[r["label"], _num(r.get("whole")), _num(r.get("recombined")), _pct(r.get("delta_pct")), _u(r),
                       _v(r) + (f" ({r['note']})" if r.get("note") else "")]
                      for r in rc["rows"]])
        if rc.get("dropped"):
            md += ["", f"Not measured ({len(rc['dropped'])}): " + "; ".join(d.split(':')[0].replace('.meas ', '') for d in rc["dropped"]) + "."]
        md.append("")
    md.append("_Written by Tessera Studio (ADR-002 pipeline)._")
    # one entry, one line: names and notes from a project file cannot start a heading or a verdict of their own
    return "\n".join(" ".join(ln.splitlines()) for ln in md) + "\n"
