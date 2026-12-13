import sys, re; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4] / "virtual-bench"))
from pathlib import Path
from virtual_bench.deck_runner import run_deck
fx = Path(__file__).resolve().parents[4] / "virtual-bench" / "tests" / "fixtures"
files = {p.name: p.read_text() for p in fx.iterdir()}
base = files["two_stage_buck.cir"]
print([l for l in base.splitlines() if l.lower().startswith((".tran",".options",".meas"))][:12])
def run(extra):
    t = re.sub(r"^\.end\s*$", extra + "\n.end", base, flags=re.M|re.I)
    f = dict(files); f["two_stage_buck.cir"] = t
    return run_deck("two_stage_buck.cir", f, timeout_s=300)["measurements"]
import time; t0=time.time(); a = run("* default"); print("default s", round(time.time()-t0,1)); t0=time.time(); b = run(".options method=gear"); print("gear s", round(time.time()-t0,1)); c = run(".options reltol=3e-4")
for k in a:
    va, vb, vc = a[k], b.get(k), c.get(k)
    if va is None: print(k, None); continue
    pct = lambda x: None if x is None else round((x-va)/max(abs(va),1e-12)*100, 2)
    print(f"{k:20s} {va:.5g}  gear {pct(vb)} %  reltol3e-4 {pct(vc)} %")
