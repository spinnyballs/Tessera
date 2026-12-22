"""The sealed list, the marked parts, the scoring rule, and a whole session played through."""
import random
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

import check
import circuit as ct
import session as ss
from readings import Meter

FOLDER = Path(__file__).resolve().parents[1]
CIRCUITS = {n: ct.load(FOLDER / "circuits" / f"{n}.cir") for n in ss.CIRCUITS}


def test_wrong_values_are_the_neighbours_and_a_zero_too_many_or_few():
    assert ss.wrong_values(10_000) == [1000, 5100, 100_000]
    assert ss.wrong_values(1000) == [100, 330, 2000, 10_000]


@pytest.mark.parametrize("helper", [True, False])
def test_every_draw_has_8_single_faults_and_4_healthy_builds(helper):
    for seed in range(60):
        builds = ss.draw(CIRCUITS, helper, random.Random(seed))
        assert len(builds) == 12 and [b.id for b in builds] == list(range(1, 13))
        assert sum(b.fault is None for b in builds) == 4
        assert Counter(b.circuit for b in builds) == {n: 3 for n in ss.CIRCUITS}
        faults = [(b.circuit, b.fault) for b in builds if b.fault]
        assert len(faults) == len(set(faults)) == 8
        assert {c for c, _ in faults} == set(ss.CIRCUITS)
        if not helper:
            assert {f.kind for _, f in faults} == {"value"}


def test_draws_differ():
    drawn = {tuple((b.circuit, b.fault) for b in ss.draw(CIRCUITS, True, random.Random(s))) for s in range(20)}
    assert len(drawn) == 20


def test_marked_parts_match_the_builds_and_the_counts_give_nothing_away():
    sheets = set()
    for seed in range(40):
        builds = ss.draw(CIRCUITS, False, random.Random(seed))
        bags = ss.mark(builds, CIRCUITS, random.Random(seed))
        sheets.add(tuple(sorted((v, len(labels)) for v, labels in bags.items())))
        value = {label: v for v, labels in bags.items() for label in labels}
        assert len(value) == sum(map(len, bags.values())), "a label was used twice"
        used = [l for b in builds for l in b.labels.values()]
        assert len(used) == len(set(used))
        for b in builds:
            c = CIRCUITS[b.circuit]
            assert list(b.labels) == c.resistors()
            for part, label in b.labels.items():
                wrong = b.fault and b.fault.part == part
                assert value[label] == (b.fault.value if wrong else c.value(part))
    assert len(sheets) == 1
    assert max(n for _, n in sheets.pop()) <= 10, "the README says ten of each value are enough"


def test_no_fault_overstresses_a_part():
    """Every fault, simulated: resistors under 0.25 W, LED under 25 mA, transistor under 50 mA."""
    jobs = [(c, f.changes()) for c in CIRCUITS.values() for f in ss.faults(c, helper=True)]
    for (c, changes), v in zip(jobs, ct.solve(jobs)):
        assert v, changes
        volts = {**v, "0": 0.0, "vcc": 5.0}
        amps = {}
        for r in c.resistors():
            if changes.get("open") == r:
                amps[r] = 0.0
                continue
            a, b = c.nodes_of(r)
            ohm = changes.get(r, c.value(r))
            amps[r] = abs(volts[a] - volts[b]) / ohm
            assert amps[r] ** 2 * ohm < 0.25, (c.title, changes, r)
        if "D1" in c.parts:
            assert amps["R1"] < 0.025, (c.title, changes)
        if "Q1" in c.parts:
            assert max(amps.values()) < 0.050


def test_sealed_text_does_not_show_the_answers():
    builds = ss.draw(CIRCUITS, True, random.Random(3))
    text = ss.seal(builds)
    assert not re.search(r"fault|value|flip|bias|opamp|R1", text.splitlines()[1])
    assert ss.unseal(text) == builds


def test_the_loose_leg_goes_to_an_empty_row():
    used = set().union(*(c.rows() for c in CIRCUITS.values()))
    for c in CIRCUITS.values():
        for f in ss.faults(c, helper=True):
            if f.kind == "open":
                m = re.search(r"to row (\d+) (left|right)", f.do(c, used))
                assert (int(m[1]), m[2][0].upper()) not in used


BIAS_R1 = ss.Fault("value", "R1", 1000)


@pytest.mark.parametrize("script, meter, wins", [
    (dict(fail=True, named=["R1"], seconds=50), dict(named=["R1"], seconds=90), True),       # both right, faster
    (dict(fail=True, named=["R1"], seconds=95), dict(named=["R1"], seconds=90), False),      # both right, slower
    (dict(fail=True, named=["R1", "R2"], seconds=300), dict(named=["RC"], seconds=20), True),  # only one names it
    (dict(fail=True, named=["RC"], seconds=20), dict(named=[], seconds=20), True),           # spotted against missed
    (dict(fail=True, named=["RC"], seconds=20), dict(named=["RE"], seconds=90), False),      # neither names it
    (dict(fail=False, named=[], seconds=20), dict(named=["R1"], seconds=90), False),
])
def test_who_beats_whom(script, meter, wins):
    s = ss.Answer(named=script["named"], faulty=bool(script["named"]), seconds=script["seconds"], flagged=script["fail"])
    m = ss.Answer(named=meter["named"], faulty=bool(meter["named"]), seconds=meter["seconds"])
    assert ss.beats(s, m, BIAS_R1) is wins


@pytest.mark.parametrize("flagged, false_alarms, wins, passed", [
    (6, 1, 4, True), (5, 1, 4, False), (6, 2, 4, False), (6, 1, 3, False), (8, 0, 8, True),
])
def test_the_studys_pass_rule(flagged, false_alarms, wins, passed):
    assert all(ok for _, ok in ss.pass_rule(flagged, false_alarms, wins)) is passed


# ---- a whole session, with a simulated bench ---------------------------------------------------

class Bench:
    """Answers the script's prompts the way a tester would, reading a simulated circuit."""

    def __init__(self, monkeypatch, tmp_path, helper):
        self.session = tmp_path / "session"
        self.helper = helper
        self.shown = []
        self.queue = []
        monkeypatch.setattr(check, "SESSION", self.session)
        monkeypatch.setattr("builtins.input", self.answer)
        clock = iter(range(0, 100000, 7))
        monkeypatch.setattr(check, "now", lambda: next(clock))

    def answer(self, prompt=""):
        self.shown.append(prompt)
        low = prompt.lower()
        if "someone else" in low:
            return "y" if self.helper else "n"
        if "percent" in low:
            return "0.5"
        if "counts" in low:
            return "3"
        if "input resistance" in low or "tolerance" in low:
            return ""
        if "supply" in low:
            return "5.03"
        if m := re.search(r"row (\d+) (left|right)", low):
            return f"{self.volts[m[1] + m[2][0].upper()]:.2f}"
        if "healthy" in low:
            f = (self.queue.pop(0) if self.queue else self.current).fault
            return f.part if f else "h"
        return ""

    def play(self, build):
        self.current = build
        c = CIRCUITS[build.circuit]
        v, = ct.solve([(c, {"VCC": 5.03, **(build.fault.changes() if build.fault else {})})])
        self.volts = {hole: v[node] for node, hole, _ in c.reads}


@pytest.mark.parametrize("helper", [True, False])
def test_a_whole_session(monkeypatch, tmp_path, capsys, helper):
    bench = Bench(monkeypatch, tmp_path, helper)
    check.main(["setup"])
    check.main(["seal"])
    builds = ss.unseal((bench.session / "sealed.txt").read_text())
    capsys.readouterr()
    for b in builds:
        bench.play(b)
        check.main(["next"])
        shown = capsys.readouterr().out
        assert not re.search(r"\b(PASS|FAIL|expected)\b", shown), "the test must not give the prediction away"
        if not helper:
            card = shown.split("METHOD 1")[0]
            assert re.findall(r"^  (\w+) = (\w+)$", card, re.M) == list(b.labels.items()), "the card gives marks, nothing else"
            assert "instead of" not in shown
    with pytest.raises(SystemExit):
        check.main(["score"])                      # not before the review
    bench.queue = ss.review_order(builds)
    check.main(["review"])
    capsys.readouterr()
    check.main(["score"])
    out = capsys.readouterr().out
    report = (bench.session / "report.md").read_text(encoding="utf-8")
    assert "8 of 8" in out or "7 of 8" in out or "6 of 8" in out
    assert "It called 0 of 4 healthy builds FAIL" in out
    for b in builds:
        assert (b.fault.what(CIRCUITS[b.circuit]) if b.fault else "healthy") in report


def test_a_second_list_does_not_wipe_a_started_session(monkeypatch, tmp_path):
    bench = Bench(monkeypatch, tmp_path, True)
    check.main(["setup"])
    check.main(["seal"])
    bench.play(ss.unseal((bench.session / "sealed.txt").read_text())[0])
    check.main(["next"])
    with pytest.raises(SystemExit, match="already"):
        check.main(["seal"])


def test_measure_prints_a_verdict_per_reading_and_can_hide_the_numbers(monkeypatch, tmp_path, capsys):
    bench = Bench(monkeypatch, tmp_path, True)
    bench.play(ss.Build(1, "led", ss.Fault("value", "R1", 1000)))
    check.main(["measure", "led"])
    out = capsys.readouterr().out
    assert "FAIL" in out and "0.73" in out
    check.main(["measure", "led", "--no-numbers"])
    out = capsys.readouterr().out
    assert "FAIL" in out and "0.73" not in out


def test_a_reading_with_one_decimal_is_asked_for_again(monkeypatch, capsys):
    typed = iter(["5.03", "2.6", "2.60", "0.73"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(typed))
    _, got = check.take_readings(CIRCUITS["led"])
    assert [r.volts for r in got.values()] == [2.60, 0.73]
    assert "two decimals" in capsys.readouterr().out


def test_runs_from_the_command_line_in_any_folder(tmp_path):
    done = subprocess.run([sys.executable, str(FOLDER / "check.py"), "predict", "led", "--supply", "5.03"],
                          cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "row 5 left" in done.stdout and "+/-" in done.stdout


def test_all_output_is_plain_ascii():
    """An old Windows console, or output sent to a file, cannot print anything else."""
    for name in ("check.py", "session.py", "circuit.py", "readings.py", "rehearse.py"):
        assert (FOLDER / name).read_text(encoding="utf-8").isascii(), name
