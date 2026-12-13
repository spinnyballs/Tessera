#!/usr/bin/env python3
"""Regenerate the tables of docs/audit/2026-12/ripple-stress.md.

    python scripts/stress_report.py --json out.json --markdown out.md
    TESSERA_NGSPICE_ALT=/opt/ngspice42/bin/ngspice python scripts/stress_report.py ...   # adds the version columns

Sections: solver sweep, ngspice version matrix (when a second ngspice is given), edge-case decks,
scale timings, compounded error along a chain of Sub-CCTs. ``--quick`` leaves out the slow
converters and the largest generated designs; ``--only solver,edge`` runs some sections. A sweep
run that takes over 90 s is reported as an error (two settings stall the TPS5430 macro, RS-7), so
the full report takes about half an hour; the sections can run in parallel processes.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from golden_circuits import BY_NAME, GOLDEN  # noqa: E402
from stress_harness import (  # noqa: E402
    EDGE_DECKS, SOLVERS, STRESS_DIR, alt_ngspice, divider_bank, follower_chain, gain_chain, import_report,
    inverter_chain, measure, ngspice_version, spread_pct, staged,
)

SWEEP_GOLDEN = ("pwm_rc_ripple", "pulsed_load_bank", "buck_esr_ripple", "boost_openloop", "schmitt_trigger",
                "opamp_slew", "ne555_astable", "diode_clipper", "bjt_ce_bias")
SWEEP_SLOW = ("buck_openloop", "buck_ripple")
STRESS_DECKS = ("fan_pwm_spike", "buck12_pwm_load", "buck12_pwm_load_board")
#: one run may take this long before it is reported as an error (a stalled solver is a finding too)
RUN_TIMEOUT_S = 90.0


def _path(name: str) -> Path:
    return BY_NAME[name].path if name in BY_NAME else STRESS_DIR / f"{name}.cir"


def _safe(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - reported in the table
        return {"error": f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"}


def solver_section(quick: bool, alt) -> dict:
    out = {}
    names = STRESS_DECKS + SWEEP_GOLDEN + (() if quick else SWEEP_SLOW)
    for name in names:
        row = {"default": {s: _safe(lambda s=s: measure(_path(name), options=SOLVERS[s], timeout_s=RUN_TIMEOUT_S)) for s in SOLVERS}}
        if alt:
            row["alt"] = {s: _safe(lambda s=s: measure(_path(name), options=SOLVERS[s], ngspice=alt, timeout_s=RUN_TIMEOUT_S)) for s in SOLVERS}
        out[name] = row
        print(f"solver sweep: {name}", flush=True)
    return out


def version_section(quick: bool, alt) -> dict:
    """Every golden and stress deck as written, on both ngspice versions."""
    out = {}
    names = [c.name for c in GOLDEN if not (quick and c.slow)] + list(STRESS_DECKS)
    for name in names:
        out[name] = {"default": _safe(lambda: measure(_path(name), timeout_s=900)),
                     "alt": _safe(lambda: measure(_path(name), ngspice=alt, timeout_s=900))}
        print(f"version matrix: {name}", flush=True)
    return out


def edge_section() -> dict:
    from virtual_bench.deck_runner import DeckRejected, DeckRunError, run_deck

    out = {}
    for e in EDGE_DECKS:
        row = {"what": e.what, "import_expected_to_flag": bool(e.import_says)}
        t0 = time.perf_counter()
        try:
            said = import_report(e.files)
            row["import"] = "ok" if not said else "; ".join(s[:120] for s in said[:2])
            row["import_flags_it"] = (not e.import_says) or any(w in s for s in said for w in e.import_says)
        except Exception as x:  # noqa: BLE001
            row["import"] = f"TRACEBACK {type(x).__name__}: {str(x)[:100]}"
            row["import_flags_it"] = False
        row["import_s"] = round(time.perf_counter() - t0, 2)
        t0 = time.perf_counter()
        try:
            r = run_deck("m.cir", e.files, timeout_s=30)
            row["run"] = f"ran: vb = {r['measurements'].get('vb')}"
        except (DeckRejected, DeckRunError) as x:
            row["run"] = f"{type(x).__name__}: {str(x).splitlines()[0][:140]}"
        except Exception as x:  # noqa: BLE001
            row["run"] = f"TRACEBACK {type(x).__name__}: {str(x)[:100]}"
        row["run_s"] = round(time.perf_counter() - t0, 2)
        out[e.name] = row
    print("edge decks done", flush=True)
    return out


def scale_section(quick: bool) -> dict:
    out = {}
    plans = [("divider_bank", divider_bank, (10, 25, 50, 100) + (() if quick else (200,))),
             ("follower_chain", follower_chain, (4, 8, 16, 32)),
             ("gain_chain", gain_chain, (4, 8, 16)),
             ("inverter_chain", inverter_chain, (2, 4, 8))]
    for label, gen, sizes in plans:
        for n in sizes:
            for prof in ("rev1", "tessera-24-modular"):
                dmap, _spec, part, t = staged(gen(n), prof)
                out[f"{label}({n}) on {prof}"] = {
                    "parts": len(dmap.parts), "subccts": len(part.subccts), "feasible": bool(part.feasible),
                    "parse_s": round(t["parse"], 3), "map_s": round(t["map"], 3), "partition_s": round(t["partition"], 2),
                    "issue": (part.issues[0].message[:140] if part.issues else ""),
                }
            print(f"scale: {label}({n})", flush=True)
    return out


def chain_section(quick: bool) -> dict:
    from virtual_bench.recombine import recombine
    from virtual_bench.subcct_eval import evaluate_partition

    out = {}
    for n in (4, 8) + (() if quick else (16,)):
        dmap, spec, part, _t = staged(gain_chain(n), "rev1")
        t0 = time.perf_counter()
        ev = evaluate_partition(dmap, spec, part)
        t1 = time.perf_counter()
        rc = recombine(dmap, spec, part)
        worst = max((abs(r["delta_pct"]) for sc in ev["subccts"] for r in sc["rows"]
                     if r.get("delta_pct") is not None and r["verdict"] != "N/A"), default=None)
        out[f"gain_chain({n}) on rev1"] = {
            "subccts": len(part.subccts), "evaluate_s": round(t1 - t0, 1), "worst_subcct_delta_pct": worst,
            "eval_verdict": ev["verdict"],
            "fail_rows": sorted({r["label"] for sc in ev["subccts"] for r in sc["rows"] if r["verdict"] == "FAIL"}),
            "recombined_gain": next((r["recombined"] for r in rc["rows"] if r["label"] == "gain"), None),
            "recombine_verdict": rc["verdict"],
        }
        print(f"chain: gain_chain({n})", flush=True)
    return out


def _fmt(v) -> str:
    if isinstance(v, dict):
        return "error"
    if v is None:
        return "n/a"
    return f"{v:.4g}"


def to_markdown(res: dict) -> str:
    md = [f"ngspice: default = {res['ngspice']['default']}" + (f", alt = {res['ngspice']['alt']}" if res['ngspice'].get('alt') else ""), ""]
    md += ["## Solver sweep", "", "| Deck | Metric | " + " | ".join(SOLVERS) + " | spread % |", "|---|---|" + "---|" * (len(SOLVERS) + 1)]
    for name, row in res["solver"].items():
        for which in row:
            metrics = sorted({k for s in row[which].values() if "error" not in s for k in s})
            for m in metrics:
                vals = [None if "error" in row[which][s] else row[which][s].get(m) for s in SOLVERS]
                sp = spread_pct(vals)
                tag = name if which == "default" else f"{name} (alt)"
                md.append(f"| {tag} | {m} | " + " | ".join(_fmt(v) for v in vals) + f" | {sp:.2f} |" if sp is not None else f"| {tag} | {m} | n/a |")
    if res.get("versions"):
        md += ["", "## ngspice version matrix", "", "| Deck | Metric | default | alt | diff % |", "|---|---|---|---|---|"]
        for name, row in res["versions"].items():
            a, b = row["default"], row["alt"]
            if "error" in a or "error" in b:
                md.append(f"| {name} | - | {a.get('error', 'ok')} | {b.get('error', 'ok')} | |")
                continue
            for m in a:
                x, y = a[m], b.get(m)
                d = None if x in (None, 0) or y is None else (y - x) / abs(x) * 100
                md.append(f"| {name} | {m} | {_fmt(x)} | {_fmt(y)} | {'' if d is None else f'{d:+.2f}'} |")
    md += ["", "## Edge-case decks", "", "| Deck | What | Import says | Flags it | Run | s |", "|---|---|---|---|---|---|"]
    for name, r in res["edge"].items():
        md.append(f"| {name} | {r['what']} | {r['import']} | {'n/a' if not r['import_expected_to_flag'] else 'yes' if r['import_flags_it'] else 'NO'} | {r['run']} | {r['run_s']} |")
    md += ["", "## Scale", "", "| Design | Parts | Sub-CCTs | Feasible | parse s | map s | partition s | First issue |", "|---|---|---|---|---|---|---|---|"]
    for name, r in res["scale"].items():
        md.append(f"| {name} | {r['parts']} | {r['subccts']} | {r['feasible']} | {r['parse_s']} | {r['map_s']} | {r['partition_s']} | {r['issue']} |")
    md += ["", "## Chain of Sub-CCTs", "", "| Design | Sub-CCTs | evaluate s | worst per-Sub-CCT delta % | FAIL rows | recombined gain | recombine verdict |", "|---|---|---|---|---|---|---|"]
    for name, r in res["chain"].items():
        md.append(f"| {name} | {r['subccts']} | {r['evaluate_s']} | {_fmt(r['worst_subcct_delta_pct'])} | {', '.join(r['fail_rows'])} | {_fmt(r['recombined_gain'])} | {r['recombine_verdict']} |")
    return "\n".join(md) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", type=Path)
    ap.add_argument("--markdown", type=Path)
    ap.add_argument("--quick", action="store_true", help="leave out the slow converters and the largest designs")
    ap.add_argument("--only", default="solver,versions,edge,scale,chain", help="comma-separated sections to run")
    args = ap.parse_args()
    only = set(args.only.split(","))
    alt = alt_ngspice()
    res = {"ngspice": {"default": ngspice_version(), "alt": ngspice_version(alt) if alt else None}}
    res["solver"] = solver_section(args.quick, alt) if "solver" in only else {}
    res["versions"] = version_section(args.quick, alt) if alt and "versions" in only else {}
    res["edge"] = edge_section() if "edge" in only else {}
    res["scale"] = scale_section(args.quick) if "scale" in only else {}
    res["chain"] = chain_section(args.quick) if "chain" in only else {}
    if args.json:
        args.json.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    md = to_markdown(res)
    if args.markdown:
        args.markdown.write_text(md, encoding="utf-8")
    else:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
