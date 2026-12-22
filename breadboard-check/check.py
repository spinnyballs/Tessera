#!/usr/bin/env python3
"""Check a breadboard against its simulation, with a multimeter. README.md has the instructions.

    python check.py setup            say what meter and resistors you have
    python check.py predict led      expected voltages, with their bands
    python check.py measure led      type in readings, get PASS / FAIL / can't tell
    python check.py seal             draw the sealed fault list for the bench test
    python check.py next             run the next of the 12 builds
    python check.py review           afterwards, at the desk: name the faulty part from the tables
    python check.py score            open the list and score the test

A circuit is led, bias, switch, opamp, or the path of your own circuit file.
Needs Python 3.10 and ngspice, nothing else.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, TypeVar

import circuit as ct
import session as ss
from readings import Judged, Meter, Reading, combine, judge, say

HERE = Path(__file__).resolve().parent
SESSION = HERE / "session"
now = time.monotonic
T = TypeVar("T")

DEFAULTS = {"percent": 1.0, "counts": 3.0, "ohms": 10e6, "tolerance": 5.0}


# ---- small helpers ---------------------------------------------------------------------------

def load(name: str) -> ct.Circuit:
    return ct.load(HERE / "circuits" / f"{name}.cir" if name in ss.CIRCUITS else Path(name))


def ask(prompt: str, read: Callable[[str], T]) -> T:
    while True:
        try:
            return read(input(prompt).strip())
        except (ValueError, ct.CircuitError) as e:
            print(f"  {e}")


def ask_number(prompt: str, default: float) -> float:
    return ask(f"{prompt} [{default:g}]: ", lambda t: ct.number(t) if t else default)


def pause(text: str) -> None:
    input(f"{text} ")


def clear() -> None:
    if sys.stdout.isatty():
        os.system("cls" if os.name == "nt" else "clear")


def read_json(name: str) -> Optional[dict]:
    path = SESSION / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def write_json(name: str, data: dict) -> None:
    SESSION.mkdir(parents=True, exist_ok=True)
    draft = SESSION / f"{name}.new"
    draft.write_text(json.dumps(data, indent=1), encoding="utf-8")
    draft.replace(SESSION / name)


def bench() -> Tuple[Meter, float]:
    s = read_json("setup.json")
    if s is None:
        print("No setup yet, so this assumes a 1 % + 3 counts meter and 5 % resistors. 'check.py setup' changes that.\n")
        s = DEFAULTS
    return Meter(s["percent"], s["counts"], s["ohms"]), s["tolerance"]


def where(hole: str, what: str) -> str:
    return ", ".join(t for t in (ct._say(hole) if hole else "", what) if t)


# ---- readings and tables ---------------------------------------------------------------------

def take_readings(c: ct.Circuit) -> Tuple[Reading, Dict[str, Reading]]:
    nominal = c.value(c.supply)

    def supply(text: str) -> Reading:
        r = volts(text)
        if abs(r.volts - nominal) > 0.1 * abs(nominal):
            raise ValueError(f"The supply should be within 10 % of {nominal:g} V. Fix that first, then measure it again.")
        return r

    def volts(text: str) -> Reading:
        r = Reading.parse(text)
        if r.step > 0.05 and abs(r.volts) < 20:
            raise ValueError("Type at least two decimals, like 2.60. If the meter shows fewer, turn it to a lower range.")
        return r

    print("Black probe on the - rail for every reading. Type every digit the meter shows, zeros too.")
    v = ask("  Supply, + rail: ", supply)
    return v, {n: ask(f"  {n.upper()}, {where(h, what)}: ", volts) for n, h, what in c.reads}


def table(c: ct.Circuit, supply: Reading, got: Dict[str, Reading], meter: Meter, tol: float,
          p: Optional[Dict[str, ct.Prediction]] = None) -> Dict[str, Judged]:
    p = p or ct.predict(c, meter, tol, supply)
    floor = ct.floor_volts(c, supply)
    return {n: judge(p[n].volts, p[n].u(meter.error(r)), r, floor) for n, r in got.items()}


def overall(rows: Dict[str, Judged]) -> str:
    return combine((r.verdict, r.span) for r in rows.values())[0]


def table_lines(c: ct.Circuit, rows: Dict[str, Judged], numbers: bool = True) -> List[str]:
    points = {n: f"{n.upper()}, {where(h, what)}" for n, h, what in c.reads}
    wide = max(map(len, points.values()))
    out = [f"  {'point':<{wide}}  measured           expected  off by  verdict"] if numbers else []
    for n, point in points.items():
        r = rows[n]
        read = f"{r.reading.volts:.{max(2, round(-math.log10(r.reading.step)))}f} V"
        middle = f"{read:>8}  {r.expected:>6.2f} +/- {r.u:.2f} V  {r.delta_pct:>+5.0f}%  " if numbers else ""
        out.append(f"  {point:<{wide}}  {middle}{say(r.verdict, r.span)}")
    return out


def conclusion(rows: Dict[str, Judged]) -> str:
    v = overall(rows)
    if v == "FAIL":
        return "FAIL: something is wrong. One wrong part can move several readings, so it may not sit at the worst one."
    if v == "PASS":
        return "PASS: every reading is within 2 %."
    if v == "WARN":
        return "WARN: something is between 2 % and 10 % off. No reading is more than 10 % off."
    return "No FAIL. Some readings can't be told apart from ordinary part tolerance, which is normal on a breadboard."


# ---- everyday commands -----------------------------------------------------------------------

def cmd_setup(_: argparse.Namespace) -> None:
    print(f"ngspice: {ct.find_ngspice()}\n")
    print("Look up the DC volts line in your meter's manual, on the range that shows 5 V.")
    print("It looks like '+/-(0.5 % + 3)'. If you can't find it, press Enter each time.")
    s = {
        "percent": ask_number("  Percent of reading", DEFAULTS["percent"]),
        "counts": ask_number("  Counts (last digits)", DEFAULTS["counts"]),
        "ohms": 1e6 * ask_number("  Input resistance in megohm: 10 for most, 1 for many of the cheapest", DEFAULTS["ohms"] / 1e6),
        "tolerance": ask_number("Resistor tolerance in percent, gold band 5, brown band 1", DEFAULTS["tolerance"]),
    }
    if s["ohms"] < 1e5:
        raise ct.CircuitError("That input resistance is too low for a multimeter. Type 10 or 1.")
    write_json("setup.json", s)
    print("Saved.")


def cmd_predict(a: argparse.Namespace) -> None:
    c = load(a.circuit)
    meter, tol = bench()
    supply = Reading.parse(a.supply) if a.supply else None
    print(f"{c.title}, supply {supply.volts if supply else c.value(c.supply):g} V\n")
    for (n, h, what), p in zip(c.reads, ct.predict(c, meter, tol, supply).values()):
        u = p.u(meter.error(Reading(p.volts, 0.01)))
        main = sorted(p.half_widths, key=p.half_widths.get, reverse=True)[:2]
        print(f"  {n.upper() + ', ' + where(h, what):<40}{p.volts:>7.2f} +/- {u:.2f} V   mostly from {' and '.join(main)}")


def cmd_wiring(a: argparse.Namespace) -> None:
    print("\n".join(load(a.circuit).wiring()))


def cmd_measure(a: argparse.Namespace) -> None:
    c = load(a.circuit)
    meter, tol = bench()
    print(c.title)
    supply, got = take_readings(c)
    rows = table(c, supply, got, meter, tol)
    print()
    print("\n".join(table_lines(c, rows, numbers=not a.no_numbers)))
    print("\n" + conclusion(rows))


# ---- the bench test --------------------------------------------------------------------------

def circuits() -> Dict[str, ct.Circuit]:
    return {n: load(n) for n in ss.CIRCUITS}


def state() -> Tuple[List[ss.Build], dict]:
    path = SESSION / "sealed.txt"
    if not path.exists():
        sys.exit("There is no sealed list yet. Run 'check.py seal' first.")
    return ss.unseal(path.read_text(encoding="utf-8")), read_json("session.json")


def cmd_seal(_: argparse.Namespace) -> None:
    if read_json("setup.json") is None:
        sys.exit("Run 'check.py setup' first.")
    old = read_json("session.json")
    if old and old["runs"]:
        sys.exit(f"A test is already under way. To start again, rename or delete the folder {SESSION}.")
    helper = ask("Will someone else plant the faults for you? (y/n): ", _yes)
    cs = circuits()
    rng = random.SystemRandom()
    builds = ss.draw(cs, helper, rng)
    bags = {} if helper else ss.mark(builds, cs, rng)
    write_json("session.json", {"helper": helper, "planted": 0, "runs": {}, "review": {}})
    (SESSION / "sealed.txt").write_text(ss.seal(builds), encoding="utf-8")
    print("\nThe list is drawn and sealed: 12 builds, 8 with one fault, 4 healthy, in random order.")
    if helper:
        print("Your helper needs these loose resistors: " + ", ".join(ct.ohms(v) for v in ss.KIT if v < 1e6) + ".")
    else:
        print("\nWrap each of these resistors in masking tape so its bands are hidden, and write the mark on the tape.")
        print("Some are never used. Don't keep this sheet once you are done.\n")
        for v, labels in bags.items():
            print(f"  {ct.ohms(v):>5}: " + "  ".join(labels))
    print("\nThen run 'check.py next'.")


def _yes(text: str) -> bool:
    if text.lower() not in ("y", "yes", "n", "no"):
        raise ValueError("Type y or n.")
    return text.lower().startswith("y")


def clocked(prompt: str) -> float:
    start = now()
    input(prompt)
    return now() - start


def ask_part(c: ct.Circuit) -> Tuple[List[str], bool]:
    """(parts named, said faulty)."""
    names = {p.upper(): p for p in c.suspects()}

    def read(text: str) -> Tuple[List[str], bool]:
        words = text.upper().replace(",", " ").split()
        if words == ["H"]:
            return [], False
        if words == ["?"]:
            return [], True
        if not 1 <= len(words) <= 2 or any(w not in names for w in words):
            raise ValueError(f"Type h, ?, or one or two of: {' '.join(names)}")
        return [names[w] for w in words], True

    print(f"  Parts: {' '.join(names)}")
    return ask("  h = healthy, ? = faulty but no idea where, or the one or two parts you would check first: ", read)


def plant(b: ss.Build, builds: List[ss.Build], cs: Dict[str, ct.Circuit], helper: bool) -> None:
    c = cs[b.circuit]
    if not helper:
        print("Power off. Take this circuit's resistors out and put these marked ones in:")
        for part, label in b.labels.items():
            print(f"  {part} = {label}")
        pause("Power on when they are in, then press Enter.")
        return
    pause("Tester: hand the computer to your helper and look away. Helper: press Enter.")
    clear()
    before = builds[b.id - 2] if b.id > 1 else None
    used = set().union(*(x.rows() for x in cs.values()))
    print("HELPER ONLY. Turn the power off, then:\n")
    if before and before.fault:
        print(f"  Undo the last one, in the {cs[before.circuit].title} circuit:")
        print(f"    {before.fault.undo(cs[before.circuit])}\n")
    print(f"  In the {c.title} circuit:")
    print("    " + (b.fault.do(c, used) if b.fault else f"Take {b.touch} out and put the same part back exactly as it was. That is all."))
    print("\nPut spare parts out of sight, turn the power on, and say nothing about what you did.")
    pause("Press Enter to clear this screen.")
    clear()
    pause("Tester: over to you. Press Enter.")


def cmd_next(_: argparse.Namespace) -> None:
    builds, s = state()
    b = next((b for b in builds if str(b.id) not in s["runs"]), None)
    if b is None:
        sys.exit("All 12 builds are done. Run 'check.py review' next.")
    cs = circuits()
    c = cs[b.circuit]
    print(f"Build {b.id} of {len(builds)}: the {c.title} circuit.\n")
    if s["planted"] != b.id:
        plant(b, builds, cs, s["helper"])
        s["planted"] = b.id
        write_json("session.json", s)

    print(f"\nMETHOD 1: the meter alone, on the {c.title} circuit.")
    print("Use the meter any way you like, with the circuit diagram and a calculator. Leave every leg in its hole.")
    print("Is it healthy? If not, which part? Stop at 5 minutes if you have no answer.")
    pause("Press Enter to start the clock.")
    alone = clocked("Clock running. Press Enter the moment you have decided. ")
    named, faulty = ask_part(c)

    print("\nMETHOD 2: the script. Take these readings and type them in.")
    pause("Press Enter to start the clock.")
    start = now()
    supply, got = take_readings(c)
    took = now() - start
    while input("Typed one wrong? r = do the readings again, Enter = keep them: ").strip().lower() == "r":
        start = now()
        supply, got = take_readings(c)
        took = now() - start

    s["runs"][str(b.id)] = {
        "meter": {"named": named, "faulty": faulty, "seconds": round(alone, 1)},
        "supply": asdict(supply),
        "readings": {n: asdict(r) for n, r in got.items()},
        "seconds": round(took, 1),
    }
    write_json("session.json", s)
    left = len(builds) - len(s["runs"])
    print("\nSaved. The result stays hidden until the end. " + (f"{left} to go: run 'check.py next' again." if left else "That was the last one: run 'check.py review'."))


def judged(b: ss.Build, s: dict, c: ct.Circuit) -> Dict[str, Judged]:
    meter, tol = bench()
    run = s["runs"][str(b.id)]
    return table(c, Reading(**run["supply"]), {n: Reading(**r) for n, r in run["readings"].items()}, meter, tol)


def cmd_review(_: argparse.Namespace) -> None:
    builds, s = state()
    if len(s["runs"]) < len(builds):
        sys.exit(f"{len(builds) - len(s['runs'])} builds are still to do. Run 'check.py next' first.")
    todo = [b for b in ss.review_order(builds) if str(b.id) not in s["review"]]
    if not todo:
        sys.exit("The review is done. Run 'check.py score'.")
    cs = circuits()
    print("Now the tables, in a new order. No meter: only the table and the circuit diagram.")
    for b in todo:
        c = cs[b.circuit]
        rows = judged(b, s, c)
        pause(f"\n{len(ss.CIRCUITS) * ss.BUILDS_EACH - len(s['review'])} to go. Next is the {c.title} circuit. Press Enter to start the clock.")
        clear()
        print(f"\n{c.title}\n" + "\n".join(table_lines(c, rows)) + "\n\n" + conclusion(rows) + "\n")
        took = clocked("Clock running. Press Enter the moment you have decided. ")
        named, faulty = ask_part(c)
        s["review"][str(b.id)] = {"named": named, "faulty": faulty, "seconds": round(took, 1)}
        write_json("session.json", s)
    print("\nDone. Run 'check.py score'.")


def cmd_score(_: argparse.Namespace) -> None:
    builds, s = state()
    if len(s["review"]) < len(builds):
        sys.exit("Finish the builds ('check.py next') and the desk round ('check.py review') first.")
    cs = circuits()
    meter, tol = bench()
    flagged = false_alarms = wins = meter_alarms = 0
    lines, detail = [], []
    for b in builds:
        c, run, rev = cs[b.circuit], s["runs"][str(b.id)], s["review"][str(b.id)]
        rows = judged(b, s, c)
        script = ss.Answer(rev["named"], rev["faulty"], run["seconds"] + rev["seconds"], overall(rows) == "FAIL")
        alone = ss.Answer(**run["meter"])
        win = bool(b.fault) and ss.beats(script, alone, b.fault)
        if b.fault:
            flagged += script.flagged
            wins += win
        else:
            false_alarms += script.flagged
            meter_alarms += alone.faulty
        truth = b.fault.what(c) if b.fault else "healthy"
        lines.append(
            f"| {b.id} | {c.title} | {truth} | {'FAIL' if script.flagged else 'no FAIL'} | {_answer(script)} | {_answer(alone)} | "
            f"{'script' if win else '-' if not b.fault else 'meter or neither'} |"
        )
        detail += [f"Build {b.id}, {c.title}: {truth}. Supply {run['supply']['volts']:g} V.", *table_lines(c, rows), ""]
    rule = ss.pass_rule(flagged, false_alarms, wins)
    verdict = "PASSED" if all(ok for _, ok in rule) else "NOT PASSED"
    summary = [f"- {'yes' if ok else 'NO'}: {text}" for text, ok in rule]
    summary.append(f"- For comparison, the meter alone called {meter_alarms} of {ss.HEALTHY} healthy builds faulty.")
    print(f"\nStep 0: {verdict}\n" + "\n".join(summary))
    report = [
        "# Breadboard check, step 0", "", f"**{verdict}**", "", *summary, "",
        f"Meter {meter.percent:g} % + {meter.counts:g} counts, {ct.ohms(meter.ohms)} ohm. Resistors {tol:g} %. "
        f"Faults planted by {'a helper' if s['helper'] else 'marked parts'}.", "",
        "| Build | Circuit | What it was | Script | Script and table: answer | Meter alone: answer | Winner |",
        "|---|---|---|---|---|---|---|", *lines, "",
        "Script time is taking the readings plus reading the table. Twelve builds is a small test: it says go or stop, "
        "not how accurate the method is.", "", "## Every reading", "", "```", *detail, "```", "",
    ]
    path = SESSION / "report.md"
    path.write_text("\n".join(report), encoding="utf-8")
    print(f"\nWhat each build was, and every reading, is in {path}")
    last = builds[-1]
    if s["helper"] and last.fault:
        print(f"The last fault is still in the {cs[last.circuit].title} circuit: {last.fault.undo(cs[last.circuit])}")


def _answer(a: ss.Answer) -> str:
    return f"{' or '.join(a.named) if a.named else 'faulty' if a.faulty else 'healthy'}, {a.seconds:.0f} s"


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True, metavar="command")
    for name, run in (("setup", cmd_setup), ("predict", cmd_predict), ("wiring", cmd_wiring), ("measure", cmd_measure),
                      ("seal", cmd_seal), ("next", cmd_next), ("review", cmd_review), ("score", cmd_score)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        if name in ("predict", "wiring", "measure"):
            p.add_argument("circuit", help="led, bias, switch, opamp, or a circuit file")
        if name == "predict":
            p.add_argument("--supply", help="the supply as you measured it, for example 5.03")
        if name == "measure":
            p.add_argument("--no-numbers", action="store_true", help="hide the expected voltages")
    a = ap.parse_args(argv)
    try:
        a.run(a)
    except ct.CircuitError as e:
        sys.exit(f"Problem: {e}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped. Nothing from this step was saved; run the same command again to carry on.")


if __name__ == "__main__":
    main()
