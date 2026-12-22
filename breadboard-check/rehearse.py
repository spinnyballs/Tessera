#!/usr/bin/env python3
"""Rehearse the bench test on simulated builds: what should DC readings catch, and what can't they?

    python rehearse.py                 5 % resistors, 1 % + 3 counts meter
    python rehearse.py --tolerance 1

Every build gets random parts inside the ranges in the circuit files and a random meter error. The model
judges itself here, so this is the best the script could do. The bench test is what finds out the rest.
"""
from __future__ import annotations

import argparse
import math
import random
from typing import Dict, List, Mapping, Optional, Tuple

import circuit as ct
import session as ss
from check import load, overall, table
from readings import Meter, Reading

SUPPLY = 5.0


def random_parts(c: ct.Circuit, tol: float, rng: random.Random, changes: Mapping[str, object] = {}) -> Dict[str, object]:
    out: Dict[str, object] = {c.supply: SUPPLY}
    for r in c.resistors():
        out[r] = float(changes.get(r, c.value(r))) * (1 + rng.uniform(-tol, tol) / 100)
    for key, (lo, hi, _) in c.spreads.items():
        out[key] = math.exp(rng.uniform(math.log(lo), math.log(hi))) if lo > 0 else rng.uniform(lo, hi)
    out.update({k: v for k, v in changes.items() if k in ("open", "flip")})
    return out


def judge_builds(c: ct.Circuit, changes: List[Mapping[str, object]], meter: Meter, tol: float, rng: random.Random) -> List[Optional[str]]:
    """The script's verdict on one random build per entry of ``changes``."""

    def shown(volts: float) -> Reading:
        exact = Reading(volts, 0.01)
        return Reading(round(volts + rng.uniform(-1, 1) * meter.error(exact), 2), 0.01)

    p = ct.predict(c, meter, tol, Reading(SUPPLY, 0.01))
    out = []
    for v in ct.solve([(c, random_parts(c, tol, rng, ch)) for ch in changes]):
        out.append(v and overall(table(c, Reading(SUPPLY, 0.01), {n: shown(x) for n, x in v.items()}, meter, tol, p)))
    return out


def smallest_visible(c: ct.Circuit, part: str, meter: Meter, tol: float) -> Tuple[Optional[float], Optional[float]]:
    """How many times too small and too big a resistor must be before the reading is a FAIL, all else nominal."""
    p = ct.predict(c, meter, tol, Reading(SUPPLY, 0.01))
    steps = [1.02 ** i for i in range(1, 350)]
    found = []
    for sign in (-1, 1):
        got = ct.solve([(c, {part: c.value(part) * f ** sign}) for f in steps])
        hit = [f for f, v in zip(steps, got) if v and overall(table(c, Reading(SUPPLY, 0.01), {n: Reading(x, 0.01) for n, x in v.items()}, meter, tol, p)) == "FAIL"]
        found.append(hit[0] if hit else None)
    return found[0], found[1]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tolerance", type=float, default=5.0, help="resistor tolerance in percent")
    ap.add_argument("--percent", type=float, default=1.0, help="meter: percent of reading")
    ap.add_argument("--counts", type=float, default=3.0, help="meter: counts")
    ap.add_argument("--builds", type=int, default=200, help="healthy builds per circuit; faults get a tenth of this each")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    meter, tol, rng = Meter(a.percent, a.counts), a.tolerance, random.Random(a.seed)
    cs = {n: load(n) for n in ss.CIRCUITS}
    each = max(a.builds // 10, 1)

    print(f"Resistors {tol:g} %, meter {meter.percent:g} % + {meter.counts:g} counts\n")
    alarm: Dict[str, float] = {}
    caught: Dict[Tuple[str, ss.Fault], float] = {}
    for n, c in cs.items():
        healthy = judge_builds(c, [{}] * a.builds, meter, tol, rng)
        alarm[n] = healthy.count("FAIL") / len(healthy)
        fs = ss.faults(c, helper=True)
        verdicts = judge_builds(c, [f.changes() for f in fs for _ in range(each)], meter, tol, rng)
        for i, f in enumerate(fs):
            mine = [v for v in verdicts[i * each:(i + 1) * each] if v]
            caught[n, f] = mine.count("FAIL") / len(mine) if mine else 0.0
        seen = [f for f in fs if caught[n, f] >= 0.8]
        print(f"{c.title}: healthy builds called FAIL {alarm[n]:.1%}, called PASS on every reading {healthy.count('PASS') / len(healthy):.0%}. "
              f"Faults caught {len(seen)} of {len(fs)}.")
        for f in fs:
            if f not in seen:
                print(f"    missed: {f.what(c)} (caught {caught[n, f]:.0%} of the time)")

    print("\nHow wrong must one resistor be before the script says FAIL?")
    for n, c in cs.items():
        for r in c.resistors():
            low, high = smallest_visible(c, r, meter, tol)
            say = [f"{f:.2g} times too {w}" if f else f"never when too {w}" for f, w in ((low, "small"), (high, "big"))]
            print(f"    {c.title}, {r} ({ct.ohms(c.value(r))}): {say[0]}, {say[1]}")

    c = load("switch")
    sense = ct.ohms(c.value("R2"))
    for w in c.lines:
        if w[0] == "R2":
            w[-1] = "0.01"
    wrong = [f for f in ss.faults(cs["led"], helper=False) if f.part == "R1"]
    got = judge_builds(c, [f.changes() for f in wrong for _ in range(each)], meter, tol, rng)
    print(f"\nThe switch without its {sense} ohm R2: a wrong R1 ({', '.join(ct.ohms(f.value) for f in wrong)}) "
          f"is caught in {got.count('FAIL')} of {len(got)} builds.")

    for helper in (True, False):
        ok = 0
        for _ in range(2000):
            builds = ss.draw(cs, helper, rng)
            hits = sum(rng.random() < caught[b.circuit, b.fault] for b in builds if b.fault)
            false = sum(rng.random() < alarm[b.circuit] for b in builds if not b.fault)
            ok += hits >= ss.NEED_FLAGGED and false <= ss.ALLOW_FALSE
        print(f"\nIf real parts behave like the model, {'a helper-planted' if helper else 'a marked-parts'} test flags enough faults "
              f"without too many false alarms {ok / 2000:.0%} of the time.", end="")
    print()


if __name__ == "__main__":
    main()
