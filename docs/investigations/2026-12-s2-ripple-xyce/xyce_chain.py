"""Pure-Xyce chain: run the dual-fan whole deck in Xyce, feed its waveforms to Studio's own S2 deck builder
(the same capture compression and load fitting as the Δ audit), and save the S2 isolated/board decks.

Usage: python3 xyce_chain.py OUTDIR [TSTOP]
"""
from pathlib import Path as _P
VB = _P(__file__).resolve().parents[3] / "virtual-bench"  # repo virtual-bench/
import csv
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(VB))
sys.path.insert(0, str(VB / "tests"))
sys.path.insert(0, str(_P(__file__).resolve().parent))
from ng2xyce import convert  # noqa: E402
from test_subcct_deck import _dual_fan  # noqa: E402
from virtual_bench import subcct_eval  # noqa: E402
from virtual_bench.deck_runner import DeckRunError, compress_pwl  # noqa: E402

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
TSTOP = sys.argv[2] if len(sys.argv) > 2 else "15.2m"
XYCE = os.environ.get("XYCE", "/opt/xyce/bin/Xyce")

dmap, spec, part = _dual_fan()
s2 = next(s for s in part.subccts if s.name == "S2")
whole = subcct_eval.build_whole_deck(dmap, part)
caps = whole.captures()

text = re.sub(r"^\.tran 100n 32m 0 100n", f".tran 100n {TSTOP} 0 100n", whole.text, flags=re.M | re.I)
xtext, used = convert(text, "ngspice", caps)
(OUT / "whole_x.cir").write_text(xtext)
t0 = time.time()
subprocess.run([XYCE, "whole_x.cir"], cwd=OUT, stdout=open(OUT / "whole_x.log", "w"), stderr=subprocess.STDOUT,
               check=True)
print("xyce whole", round(time.time() - t0), "s", flush=True)

rows = csv.reader(open(OUT / "whole_x.cir.csv"))
head = [h.strip().lower() for h in next(rows)]
data = np.array([[float(x) for x in r] for r in rows if r])
t = data[:, 0]
captures = {}
for nm in caps:
    col = data[:, head.index(nm.lower())]
    swing = float(np.ptp(col))
    tol = max(swing * subcct_eval.CAPTURE_TOL, 1e-12 if nm.startswith("i(") else 1e-9)
    xs, ys = compress_pwl(t, col, tol)
    captures[nm] = {"t": xs.tolist(), "y": ys.tolist(), "points_total": int(len(t))}
    print(nm, len(t), "->", len(xs), "points")
meas = {}
for ln in open(OUT / "whole_x.cir.mt0"):
    m = re.match(r"(\w+)\s*=\s*(\S+)", ln)
    if m:
        try:
            meas[m.group(1).lower()] = float(m.group(2))
        except ValueError:
            meas[m.group(1).lower()] = None


def fake_run(name, files, **kw):
    if name == "whole.cir":
        return {"measurements": meas, "captures": captures, "elapsed_s": 0.0, "meas_errors": {},
                "ngspice_version": "xyce-7.10"}
    (OUT / name).write_text(files[name])
    raise DeckRunError("saved for Xyce, not run here")


subcct_eval.run_deck = fake_run
subcct_eval.evaluate_partition(dmap, spec, part, subccts=[s2.index])
for mode in ("ideal", "matrix"):
    src = OUT / f"S2_{mode}.cir"
    txt = re.sub(r"^\.tran 100n 32m 0 100n", f".tran 100n {TSTOP} 0 100n", src.read_text(), flags=re.M | re.I)
    x, used = convert(txt, "ngspice", ["v(v12)"])
    (OUT / f"S2_{mode}_x.cir").write_text(x)
    print("wrote", f"S2_{mode}_x.cir", used)
print("whole v12_pp", meas.get("v12_pp"))
