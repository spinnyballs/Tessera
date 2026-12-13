"""Run the golden-reference benchmark and write its results (docs/audit/2026-12/golden-circuits.md).

    python scripts/golden_report.py                       # every circuit, every profile
    python scripts/golden_report.py --circuits rc_lowpass,ina_3opamp --profiles rev1
    python scripts/golden_report.py --json results.json --markdown table.md

For each circuit: the hand value, plain ngspice, and the Studio board value (recombined, matrix
mode) on each board profile, with the error against the hand value. One-Sub-CCT designs also get
an error attribution (AWG impedance, switch resistance, pin/bus capacitance). ``--no-loops``
adds a run with project tiles off (every loop through the matrix) on tessera-24.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from golden_circuits import BY_NAME, GOLDEN, PROFILES, pct, run_ngspice, run_studio  # noqa: E402

SHORT = {"rev1": "rev1", "tessera-24": "t24", "tessera-24-modular": "t24-mod", "tessera-24-a4": "t24-a4"}


def _f(v, digits=4):
    if v is None:
        return "n/a"
    if v == 0:
        return "0"
    return f"{v:.{digits}g}"


def _e(v):
    return "n/a" if v is None else f"{v:+.2f}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--circuits", default=",".join(c.name for c in GOLDEN))
    ap.add_argument("--profiles", default=",".join(PROFILES))
    ap.add_argument("--no-loops", default="ina_3opamp,opamp_inverting,opamp_noninverting,sallen_key_lp",
                    help="circuits to run again on tessera-24 with project tiles off ('' for none)")
    ap.add_argument("--json", default=None)
    ap.add_argument("--markdown", default=None)
    args = ap.parse_args(argv)
    circuits = [BY_NAME[n] for n in args.circuits.split(",") if n]
    profiles = [p for p in args.profiles.split(",") if p]
    no_loops = {n for n in args.no_loops.split(",") if n}

    results = {"generated": time.strftime("%Y-%m-%d %H:%M"), "circuits": []}
    for c in circuits:
        t0 = time.perf_counter()
        ng = run_ngspice(c)
        entry = {"name": c.name, "title": c.title, "ngspice": ng, "studio": [],
                 "metrics": [{"name": m.name, "hand": m.hand, "tol_pct": m.tol_pct, "formula": m.formula,
                              "ngspice_gap": m.ngspice_gap} for m in c.metrics]}
        runs = [(p, True) for p in profiles] + ([("tessera-24", False)] if c.name in no_loops else [])
        for prof, loops in runs:
            r = run_studio(c, prof, loop_local=loops)
            entry["studio"].append(r.to_dict())
            print(f"{c.name:20s} {prof:20s} loops={loops!s:5s} feasible={r.feasible} subccts={r.subccts} "
                  f"board={ {k: _f(v) for k, v in r.board.items() if k in {m.name for m in c.metrics}} } "
                  f"err={r.error} t={r.elapsed_s}s", flush=True)
        entry["elapsed_s"] = round(time.perf_counter() - t0, 1)
        results["circuits"].append(entry)

    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    md = to_markdown(results, profiles)
    if args.markdown:
        Path(args.markdown).write_text(md, encoding="utf-8")
    else:
        print(md)
    return 0


def to_markdown(results: dict, profiles) -> str:
    lines = []
    head = "| Circuit | Metric | Hand | ngspice | Δ ngspice % | " + " | ".join(
        f"{SHORT.get(p, p)} | Δ %" for p in profiles) + " |"
    lines += [head, "|" + "---|" * (5 + 2 * len(profiles))]
    for e in results["circuits"]:
        for m in e["metrics"]:
            ng = e["ngspice"].get(m["name"])
            row = [e["name"], m["name"], _f(m["hand"]), _f(ng), _e(pct(ng, m["hand"]))]
            for p in profiles:
                s = next((s for s in e["studio"] if s["profile"] == p and s["loop_local"]), None)
                if s is None or not s["feasible"]:
                    row += ["does not fit", ""]
                    continue
                v = s["board"].get(m["name"])
                row += [_f(v), _e(pct(v, m["hand"]))]
            lines.append("| " + " | ".join(row) + " |")
    lines.append("")
    lines.append("Error attribution (one-Sub-CCT designs, first profile run): value with board effects removed step by step")
    lines.append("")
    lines.append("| Circuit | Profile | Metric | Board | − AWG 50 Ω | − switch R | − pin/bus C | Ideal deck | AWG % | Switch R % | C % | Rest % |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for e in results["circuits"]:
        for s in e["studio"]:
            a = s.get("attribution") or {}
            if not a or not s["loop_local"] or s["profile"] != profiles[0]:
                continue
            for m in e["metrics"]:
                n = m["name"]
                v = [a.get(k, {}).get(n) for k in ("matrix", "no_awg", "no_awg_r", "no_board", "ideal")]
                h = m["hand"]
                steps = []
                for i in range(4):
                    if v[i] is None or v[i + 1] is None:
                        steps.append("n/a")
                    else:
                        steps.append(_e((v[i] - v[i + 1]) / abs(h) * 100 if h else None))
                lines.append(f"| {e['name']} | {SHORT.get(s['profile'], s['profile'])} | {n} | " +
                             " | ".join(_f(x) for x in v) + " | " + " | ".join(steps) + " |")
    lines.append("")
    no_loop_rows = [(e, s) for e in results["circuits"] for s in e["studio"] if not s["loop_local"]]
    if no_loop_rows:
        lines.append("Project tiles off (every loop through the matrix), tessera-24")
        lines.append("")
        lines.append("| Circuit | Metric | Hand | Board, loops on project tiles | Δ % | Board, loops through matrix | Δ % |")
        lines.append("|---|---|---|---|---|---|---|")
        for e, s in no_loop_rows:
            on = next((x for x in e["studio"] if x["profile"] == s["profile"] and x["loop_local"]), None)
            for m in e["metrics"]:
                v_on = on["board"].get(m["name"]) if on and on["feasible"] else None
                v_off = s["board"].get(m["name"]) if s["feasible"] else None
                lines.append(f"| {e['name']} | {m['name']} | {_f(m['hand'])} | {_f(v_on)} | {_e(pct(v_on, m['hand']))} | "
                             f"{_f(v_off) if s['feasible'] else 'does not fit'} | {_e(pct(v_off, m['hand']))} |")
        lines.append("")
    lines.append("Pipeline notes per run")
    lines.append("")
    lines.append("| Circuit | Profile | Sub-CCTs | Eval verdict | Recombine verdict | Worst cut Δ % (isolated) | Simulation-only links | Issues | Time s |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for e in results["circuits"]:
        for s in e["studio"]:
            prof = SHORT.get(s["profile"], s["profile"]) + ("" if s["loop_local"] else " (no project tiles)")
            iso = max(s["iso_delta"].values()) if s["iso_delta"] else None
            links = "; ".join(s["sim_links"]) or "none"
            issues = "; ".join(s["issues"])[:200] or (s["error"] or "none")
            lines.append(f"| {e['name']} | {prof} | {s['subccts'] if s['feasible'] else 'does not fit'} | {s['eval_verdict']} | "
                         f"{s['recombine_verdict']} | {_f(iso, 3)} | {links} | {issues} | {s['elapsed_s']} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
