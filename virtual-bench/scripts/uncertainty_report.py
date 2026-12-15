"""Check the verdict uncertainty (ADR-005) on the golden circuits: is the estimate honest?

    python scripts/uncertainty_report.py                                  # quick circuits, rev1 + tessera-24
    python scripts/uncertainty_report.py --circuits rc_lowpass_10k --profiles tessera-24
    python scripts/uncertainty_report.py --json out.json --markdown out.md

Each circuit is evaluated Sub-CCT by Sub-CCT with the switch corners on (``corners=True``): every
board deck runs at the model R_on, then with every fabric switch at its 25 °C typical and its 85 °C
maximum. For every scored row the script recomputes the expanded uncertainty Studio gives *without*
corner runs (the linear switch-R estimate) and checks that both corner results fall inside
``Δ ± U`` (coverage; U is a ~95 % statement, so a few misses are expected), and the check that
matters for a verdict: no row the rule calls a confident PASS, WARN or FAIL may read differently
on the bare band at either corner (a contradiction). It also counts the INCONCLUSIVE verdicts.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from golden_circuits import BY_NAME, GOLDEN, _setup  # noqa: E402
from virtual_bench.subcct_eval import PASS_PCT, WARN_PCT, verdict  # noqa: E402
from virtual_bench.uncertainty import K_COVERAGE, decide  # noqa: E402

QUICK_PROFILES = ("rev1", "tessera-24")


def linear_u(row: dict) -> float | None:
    """The row's U as Studio reports it without corner runs (switch term = the linear estimate)."""
    u = row.get("uncertainty")
    if not u:
        return None
    total = 0.0
    for c in u["components"]:
        if c["source"] == "switch_r" and "estimate_half_width_pct" in c:
            total += (c["estimate_half_width_pct"] / math.sqrt(3.0)) ** 2
        else:
            total += c["u_pct"] ** 2
    return K_COVERAGE * math.sqrt(total)


def check_rows(ev: dict) -> list[dict]:
    """One record per scored row: Δ, U (linear), corner Δs, covered, nominal and new verdict."""
    out = []
    for sc in ev["subccts"]:
        for r in sc["rows"]:
            if not r.get("uncertainty"):
                continue
            d = r["delta_pct"] if r.get("delta_pct") is not None else r.get("iso_delta_pct")
            u_lin = linear_u(r)
            corners = {k: v.get("delta_pct") for k, v in (r.get("corners") or {}).items()}
            moves = [abs(v - d) for v in corners.values() if v is not None and d is not None]
            v_lin, _ = decide(d, u_lin, PASS_PCT, WARN_PCT)
            flips = sorted({verdict(v) for v in corners.values() if v is not None} - {v_lin})
            out.append({
                "subcct": sc["name"], "row": r["label"], "kind": r["kind"], "delta_pct": d,
                "iso_delta_pct": r.get("iso_delta_pct"), "U_linear_pct": u_lin, "U_pct": r["uncertainty"]["U_pct"],
                "corners": corners, "max_corner_move_pct": max(moves) if moves else None,
                "covered": (max(moves) <= u_lin + 1e-9) if (moves and u_lin is not None) else None,
                "verdict_linear": v_lin,
                "contradicted": (v_lin != "INCONCLUSIVE" and bool(flips)) if moves else None,
                "nominal": r.get("nominal_verdict"), "verdict": r["verdict"], "range": r.get("verdict_range"),
            })
    return out


def run(circuits, profiles, timeout_s: float = 900) -> dict:
    from virtual_bench.subcct_eval import evaluate_partition

    res = {"generated": time.strftime("%Y-%m-%d %H:%M"), "runs": []}
    for c in circuits:
        for prof in profiles:
            t0 = time.perf_counter()
            entry = {"circuit": c.name, "profile": prof, "rows": [], "verdict": None, "feasible": True}
            try:
                dmap, spec, part = _setup(c, prof)
                if not part.feasible:
                    entry["feasible"] = False
                else:
                    ev = evaluate_partition(dmap, spec, part, corners=True, timeout_s=timeout_s)
                    entry["verdict"], entry["range"] = ev["verdict"], ev.get("verdict_range")
                    entry["rows"] = check_rows(ev)
            except Exception as e:  # noqa: BLE001 - reported, the benchmark keeps going
                entry["error"] = f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"
            entry["elapsed_s"] = round(time.perf_counter() - t0, 1)
            res["runs"].append(entry)
            print(f"{c.name:20} {prof:18} {entry.get('verdict') or ('does not fit' if not entry['feasible'] else entry.get('error'))}"
                  f" ({entry['elapsed_s']} s)", flush=True)
    rows = [r for e in res["runs"] for r in e["rows"]]
    checked = [r for r in rows if r["covered"] is not None]
    res["summary"] = {
        "rows": len(rows),
        "corner_checked": len(checked),
        "covered": sum(1 for r in checked if r["covered"]),
        "contradicted": sum(1 for r in checked if r["contradicted"]),
        "inconclusive_linear": sum(1 for r in rows if r["verdict_linear"] == "INCONCLUSIVE"),
        "inconclusive": sum(1 for r in rows if r["verdict"] == "INCONCLUSIVE"),
        "changed": sum(1 for r in rows if r["nominal"] != r["verdict"]),
    }
    return res


def _p(v):
    return "—" if v is None else f"{v:+.2f}"


def markdown(res: dict) -> str:
    s = res["summary"]
    lines = [f"Generated {res['generated']}. {s['rows']} scored rows; the linear estimate covered both switch corners on "
             f"{s['covered']} of {s['corner_checked']} rows that have a board run, and {s['contradicted']} confident "
             f"verdicts read differently at a corner. INCONCLUSIVE: {s.get('inconclusive_linear', '?')} without corners, "
             f"{s['inconclusive']} with them; {s['changed']} verdicts differ from the bare band with corners.", "",
             "| Circuit | Profile | Row | Δ % | U % (no corners) | Δ at typ / hot R_on % | Covered | Bare band "
             "| Rule, no corners | Rule, with corners |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for e in res["runs"]:
        if not e["feasible"] or e.get("error"):
            lines.append(f"| {e['circuit']} | {e['profile']} | — | | | | | | | {'does not fit' if not e['feasible'] else e['error']} |")
            continue
        for r in e["rows"]:
            v = r["verdict"] + (f" ({r['range'][0]}–{r['range'][1]})" if r.get("range") else "")
            cor = " / ".join(_p(r["corners"].get(k)) for k in ("typ", "hot")) if r["corners"] else "—"
            cov = "—" if r["covered"] is None else ("yes" if r["covered"] else "no") + \
                (" **(contradicted)**" if r["contradicted"] else "")
            lines.append(f"| {e['circuit']} | {e['profile']} | {r['row']} | {_p(r['delta_pct'])} | "
                         f"{(r['U_linear_pct'] or 0):.2f} | {cor} | {cov} | {r['nominal']} | {r['verdict_linear']} | {v} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--circuits", default=",".join(c.name for c in GOLDEN if not c.slow))
    ap.add_argument("--profiles", default=",".join(QUICK_PROFILES))
    ap.add_argument("--json", default=None)
    ap.add_argument("--markdown", default=None)
    args = ap.parse_args(argv)
    res = run([BY_NAME[n] for n in args.circuits.split(",") if n], [p for p in args.profiles.split(",") if p])
    if args.json:
        Path(args.json).write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    md = markdown(res)
    if args.markdown:
        Path(args.markdown).write_text(md, encoding="utf-8")
    print(md.splitlines()[0])
    s = res["summary"]
    return 0 if s["contradicted"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
