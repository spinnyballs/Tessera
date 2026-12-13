"""Run the dual-fan Δ audit for S2 (whole, isolated, matrix) and save every deck exactly as ngspice gets it."""
from pathlib import Path as _P
VB = _P(__file__).resolve().parents[3] / "virtual-bench"  # repo virtual-bench/
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(VB)); sys.path.insert(0, str(VB / "tests"))
from virtual_bench import deck_runner, subcct_eval
from test_subcct_deck import _dual_fan
OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
orig_prep = deck_runner.prepare_deck
cur = {"name": "deck"}
def prep(main_text, info, signals, interp):
    t = orig_prep(main_text, info, signals, interp)
    (OUT / f"{cur['name']}.cir").write_text(t)
    return t
deck_runner.prepare_deck = prep
orig_run = subcct_eval.run_deck
def run(name, files, **kw):
    cur["name"] = name.replace(".cir", "")
    t0 = time.time(); r = orig_run(name, files, **kw)
    print(name, "elapsed", round(time.time()-t0,1), r.get("ngspice_version"), "v12_pp=", r["measurements"].get("v12_pp"), flush=True)
    return r
subcct_eval.run_deck = run
dmap, spec, part = _dual_fan()
s2 = [s for s in part.subccts if s.name == "S2"][0]
print("S2 refs", len(s2.refs), sorted(s2.refs)[:20])
rep = subcct_eval.evaluate_partition(dmap, spec, part, subccts=[s2.index])
(OUT / "report.json").write_text(json.dumps(rep, indent=1, default=str))
for r in rep["subccts"][0]["rows"]:
    if r["kind"] == "meas": print(r["label"], r["whole"], r["isolated"], r["matrix"], r["verdict"])
