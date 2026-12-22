"""Meter readings and the PASS / FAIL rule.

The rule is Tessera's ADR-005 with its 2 % and 10 % bands. ADR-005 leaves part tolerance and the
instrument out of U; here both are in it, because a real part and a real meter are being judged.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

PASS_PCT = 2.0
WARN_PCT = 10.0
_RANK = {"PASS": 0, "WARN": 1, "FAIL": 2}
_READING = re.compile(r"([+-]?)(\d*)(?:[.,](\d*))?\s*(mv|v)?", re.I)

Verdict = Tuple[str, Optional[List[str]]]


@dataclass(frozen=True)
class Reading:
    volts: float
    step: float  # one count of the last digit shown, in volts

    @classmethod
    def parse(cls, text: str) -> "Reading":
        """``1.87``, ``1,87``, ``1.870 V`` or ``187 mV``. The digits typed say how fine the display is."""
        m = _READING.fullmatch(text.strip())
        if not m or not (m[2] or m[3]):
            raise ValueError(f"'{text.strip()}' is not a voltage. Type it as the meter shows it, like 1.87 or 187 mV.")
        scale = 1e-3 if (m[4] or "").lower() == "mv" else 1.0
        decimals = m[3] or ""
        value = float(f"{m[1]}{m[2] or 0}.{decimals or 0}")
        return cls(value * scale, 10.0 ** -len(decimals) * scale)


@dataclass(frozen=True)
class Meter:
    """The DC volts line of the meter's manual: +/-(percent of reading + counts), and its input resistance."""

    percent: float = 1.0
    counts: float = 3
    ohms: float = 10e6

    def error(self, r: Reading) -> float:
        return self.percent / 100 * abs(r.volts) + self.counts * r.step


@dataclass(frozen=True)
class Judged:
    reading: Reading
    expected: float
    u: float
    delta_pct: float
    u_pct: float
    verdict: str
    span: Optional[List[str]]


def _band(pct: float) -> str:
    return "PASS" if pct <= PASS_PCT else "WARN" if pct <= WARN_PCT else "FAIL"


def decide(delta_pct: float, u_pct: float) -> Verdict:
    """ADR-005: a verdict only when both ends of delta +/- U fall in the same band."""
    a = abs(delta_pct)
    lo, hi = _band(max(a - u_pct, 0.0)), _band(a + u_pct)
    return (lo, None) if lo == hi else ("INCONCLUSIVE", [lo, hi])


def combine(verdicts: Iterable[Verdict]) -> Verdict:
    """A build is as bad as its worst reading, with the doubt carried through."""
    spans = [span or [v, v] for v, span in verdicts]
    lo = max((s[0] for s in spans), key=_RANK.__getitem__)
    hi = max((s[1] for s in spans), key=_RANK.__getitem__)
    return (lo, None) if lo == hi else ("INCONCLUSIVE", [lo, hi])


def judge(expected: float, u: float, reading: Reading, floor: float) -> Judged:
    """``floor`` stops a node that should sit near 0 V from being judged as a percentage of almost nothing."""
    ref = max(abs(expected), floor)
    delta, u_pct = 100 * (reading.volts - expected) / ref, 100 * u / ref
    verdict, span = decide(delta, u_pct)
    return Judged(reading, expected, u, delta, u_pct, verdict, span)


def say(verdict: str, span: Optional[List[str]]) -> str:
    return f"can't tell ({span[0]} or {span[1]})" if span else verdict
