"""Typed readings, the meter's own error and the ADR-005 rule."""
import sys
from pathlib import Path

import pytest

from readings import Meter, Reading, combine, decide, judge


@pytest.mark.parametrize("text, volts, step", [
    ("1.87", 1.87, 0.01), ("1.870", 1.87, 0.001), ("0,73", 0.73, 0.01), (" 2.60 V ", 2.60, 0.01),
    ("187mV", 0.187, 0.001), ("187.4 mv", 0.1874, 0.0001), ("-0.02", -0.02, 0.01), ("5", 5, 1), (".73", 0.73, 0.01),
])
def test_last_digit_typed_sets_the_step(text, volts, step):
    r = Reading.parse(text)
    assert (r.volts, r.step) == (pytest.approx(volts), pytest.approx(step))


@pytest.mark.parametrize("text", ["", "abc", "1.2.3", "1.8k", "nan", "inf", "1e3"])
def test_nonsense_is_refused(text):
    with pytest.raises(ValueError):
        Reading.parse(text)


def test_meter_error_is_percent_plus_counts():
    assert Meter(0.5, 3, 1e7).error(Reading(2.00, 0.01)) == pytest.approx(0.01 + 0.03)


@pytest.mark.parametrize("delta, u, verdict, span", [
    (1.0, 0.9, "PASS", None), (1.0, 1.5, "INCONCLUSIVE", ["PASS", "WARN"]), (5, 2, "WARN", None),
    (-34, 11, "FAIL", None), (-12, 11, "INCONCLUSIVE", ["PASS", "FAIL"]), (15, 6, "INCONCLUSIVE", ["WARN", "FAIL"]),
])
def test_rule(delta, u, verdict, span):
    assert decide(delta, u) == (verdict, span)


def test_rule_is_the_same_as_studios():
    twin = Path(__file__).resolve().parents[2] / "virtual-bench"
    if not (twin / "virtual_bench" / "uncertainty.py").exists():
        pytest.skip("not inside the Tessera repo")
    sys.path.insert(0, str(twin))
    try:
        from virtual_bench import uncertainty as adr
    except ImportError as e:
        pytest.skip(f"Studio's twin needs {e.name}")
    finally:
        sys.path.remove(str(twin))
    grid = [(d / 4, u / 4) for d in range(-80, 81) for u in range(0, 60)]
    assert all(decide(d, u) == adr.decide(d, u, 2.0, 10.0) for d, u in grid)
    rows = [("PASS", None), ("WARN", None), ("FAIL", None), ("INCONCLUSIVE", ["PASS", "WARN"]), ("INCONCLUSIVE", ["PASS", "FAIL"])]
    assert all(combine([a, b, c]) == adr.combine([a, b, c]) for a in rows for b in rows for c in rows)


def test_a_near_zero_node_is_judged_against_a_floor_not_against_itself():
    # 0.02 V expected, 0.05 V read: 150 % of itself, but 30 mV is nothing on a 5 V circuit.
    r = judge(expected=0.02, u=0.03, reading=Reading(0.05, 0.01), floor=0.1)
    assert r.delta_pct == pytest.approx(30)
    assert r.verdict == "INCONCLUSIVE"
