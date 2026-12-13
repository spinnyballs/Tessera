#!/usr/bin/env python3
"""v12 peak-to-peak from a Xyce .print csv (or ngspice raw via --raw), raw and through single-pole low-pass filters.

The filter is integrated exactly per segment on the solver's own time points (input linear in each segment),
so no resampling. Usage: ripple_bw.py FILE [--col V(V12)] [--from 14m] [--to 15m]
"""
import argparse
import csv
import math
import sys
from pathlib import Path

import numpy as np

VB = Path(__file__).resolve().parents[3] / "virtual-bench"  # repo virtual-bench/


def lpf(t, x, fc):
    tau = 1.0 / (2 * math.pi * fc)
    y = np.empty_like(x)
    y[0] = x[0]
    for k in range(1, len(t)):
        h = t[k] - t[k - 1]
        if h <= 0:
            y[k] = y[k - 1]
            continue
        a = math.exp(-h / tau)
        s = (x[k] - x[k - 1]) / h  # input slope in the segment
        # exact response of tau*y' + y = x(t) for x linear over the segment
        y[k] = x[k] - s * tau + (y[k - 1] - x[k - 1] + s * tau) * a
    return y


def load_csv(path, col):
    with open(path) as fh:
        r = csv.reader(fh)
        head = [h.strip().upper() for h in next(r)]
        it, ic = head.index("TIME"), head.index(col.upper())
        rows = [(float(row[it]), float(row[ic])) for row in r if row and row[0].strip()]
    a = np.array(rows)
    return a[:, 0], a[:, 1]


def load_raw(path, col):
    sys.path.insert(0, str(VB))
    from virtual_bench.deck_runner import read_rawfile  # type: ignore
    plots = read_rawfile(path)
    p = plots[0]
    names = [n.lower() for n in p.names]
    return np.real(p.data[:, 0]), np.real(p.data[:, names.index(col.lower())])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--col", default="V(V12)")
    ap.add_argument("--from", dest="t0", type=float, default=14e-3)
    ap.add_argument("--to", dest="t1", type=float, default=15e-3)
    ap.add_argument("--raw", action="store_true")
    a = ap.parse_args()
    t, v = (load_raw if a.raw else load_csv)(a.file, a.col)
    keep = t >= a.t0 - 50e-6  # let the filters settle before the window
    t, v = t[keep], v[keep]
    w = (t >= a.t0) & (t <= a.t1)
    out = {"points": int(w.sum()), "raw": float(np.ptp(v[w]))}
    for fc in (100e6, 20e6, 5e6):
        out[f"{fc / 1e6:g}MHz"] = float(np.ptp(lpf(t, v, fc)[w]))
    print(" ".join(f"{k}={v * 1e3:.2f}mV" if k != "points" else f"{k}={v}" for k, v in out.items()))


if __name__ == "__main__":
    main()
