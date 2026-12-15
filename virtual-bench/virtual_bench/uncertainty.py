"""Uncertainty of a Δ-audit verdict and the decision rule that uses it (ADR-005).

Until now a scorecard row was PASS when ``|Δ| <= 2 %``, however sure Studio was of Δ itself. The
literature survey (docs/research/published-literature.md §5) points at the standard way to do
better, and this module is that, kept small:

* **GUM** (JCGM 100:2008): list each source of doubt, give it a standard uncertainty ``u_i``
  (Type B here: from a datasheet range, a solver setting or another run), combine them as
  ``u_c = sqrt(sum u_i^2)`` and report the expanded uncertainty ``U = k * u_c`` with ``k = 2``
  (about 95 % coverage).
* **ASME V&V 20**: the doubt on a simulation-vs-reference difference comes from the numerics, the
  model inputs and, on hardware, the measurement. Studio knows the first two today.
* **JCGM 106 / ILAC-G8:09/2019 §4.2.3**: a statement of conformity near a limit needs a stated
  decision rule. Here it is the non-binary rule with a guard band ``w = U`` on both band edges.

The bands themselves do not move (2 % / 10 %, Roshan's decision of 2026-12-13). What changes is
that a row whose interval ``|Δ| ± U`` straddles a band edge is **INCONCLUSIVE** instead of a
confident PASS, WARN or FAIL, and says which verdicts it lies between.

Sources (all in percentage points of Δ, rectangular distributions, ``u = a / sqrt(3)`` for a
half-width ``a``):

``cut``
    The isolated run (the Sub-CCT alone, its boundary replayed from the whole design) should match
    the whole design exactly. Whatever it misses (replay, load fit, solver noise in both runs) is
    also inside the board run, so ``a = |Δ_isolated|``. Only on board-mode rows with an isolated run.
``switch_r``
    The board model uses one switch resistance per part (the CH446Q's 65 Ω is its 25 °C maximum).
    A real switch sits anywhere from its 25 °C typical to its 85 °C maximum. The part of Δ the board
    adds (``Δ_board - Δ_isolated``) is scaled over that range, with an allowance for board effects
    that do not scale with R: ``a = |cost| * spread * LINEAR_ALLOWANCE``. With the opt-in corner
    runs the board is simply run at both ends and ``a`` is the largest move.
    A measured board calibration leaves only the temperature drift.
``solver``
    ngspice's RELTOL is its relative error tolerance; each of the two runs Δ compares is taken to be
    within it: two rectangular terms of ``a = RELTOL`` (as a percentage). RELTOL is relative to the
    node voltage, not to a small ripple riding on it, so for PP rows this term can understate the
    numerics; the cut term (a second, independent solve) is what catches that in practice.
``spike``
    A fast spike above ``band_filter.SPIKE_HZ`` in a full-band PP row is beyond the board model
    (no trace inductance): ``a = (full band - below the limit) / |whole|``. A band that removes the
    spike removes this term. This is the formal form of the "check on the real board" flag.

Not a source: the design's own component tolerances. The whole design and the board run use the
same nominal part values, so a resistor that is 1 % high moves both; Δ compares the two.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .spec import SWITCH_MODELS
from .spice_expr import parse_number

__all__ = [
    "K_COVERAGE",
    "LINEAR_ALLOWANCE",
    "VERDICTS",
    "SWITCH_CORNERS",
    "SwitchCorners",
    "decision_rule",
    "decide",
    "combine",
    "verdict_text",
    "switch_spread",
    "deck_reltol",
    "row_budget",
]

#: Coverage factor: U = K_COVERAGE * u_c (about 95 % for a near-normal combination).
K_COVERAGE = 2.0
#: The linear switch-R estimate scales the board's whole Δ with R_on, but part of that Δ may not
#: move with R (pin and bus C, the AWG's 50 Ω) and can cancel the part that does, and some circuits
#: are not linear in R at all. On the golden benchmark (scripts/uncertainty_report.py, 163 rows with
#: switch-corner runs) the plain estimate covered 91 % of the corner results and let 2 confident
#: verdicts flip at a corner; 1.5x covers 97 % with none. ADR-005 §3.
LINEAR_ALLOWANCE = 1.5
#: ngspice's default RELTOL.
DEFAULT_RELTOL = 1e-3
#: Every verdict a row can carry, mildest first. INCONCLUSIVE rows also carry ``verdict_range``.
VERDICTS = ("N/A", "PASS", "WARN", "FAIL", "INCONCLUSIVE")
_RANK = {"N/A": 0, "PASS": 1, "WARN": 2, "FAIL": 3}
_SQRT3 = math.sqrt(3.0)


@dataclass(frozen=True)
class SwitchCorners:
    """Datasheet range of one switch's on-resistance (ohm)."""

    low: float  #: 25 °C typical
    max_25c: float  #: 25 °C maximum
    high: float  #: 85 °C maximum
    source: str

    @property
    def drift(self) -> float:
        """Fractional rise from 25 °C to 85 °C (what a measured calibration still leaves open)."""
        return self.high / self.max_25c - 1.0


#: On-resistance corners of the fabric switches the board model uses (others have no corner data;
#: contacts and relays are milliohms and do not move a verdict).
SWITCH_CORNERS: Dict[str, SwitchCorners] = {
    "CH446Q_PASS": SwitchCorners(
        45.0, 65.0, 80.0,
        "WCH CH446 datasheet §6.3, VDD-VEE = 12 V: 45 Ω typ, 65 Ω max at 25 °C; 80 Ω max at 85 °C",
    ),
    "ADG1414_HV": SwitchCorners(
        9.5, 11.5, 14.0,
        "ADI ADG1414 datasheet, ±15 V: 9.5 Ω typ, 11.5 Ω max at 25 °C; 14 Ω max at -40..+85 °C",
    ),
}


def decision_rule(pass_pct: float, warn_pct: float) -> dict:
    """The rule a report states next to its verdicts (JCGM 106 / ILAC-G8 asks for it in writing)."""
    return {
        "name": "guard band w = U (ILAC-G8:09/2019 §4.2.3, JCGM 106)",
        "k": K_COVERAGE,
        "pass_pct": pass_pct,
        "warn_pct": warn_pct,
        "text": (f"PASS when |Δ| + U ≤ {pass_pct:g} %, WARN when |Δ| − U > {pass_pct:g} % and |Δ| + U ≤ {warn_pct:g} %, "
                 f"FAIL when |Δ| − U > {warn_pct:g} %; otherwise INCONCLUSIVE between the verdicts either side. "
                 f"U is the expanded uncertainty of Δ (k = {K_COVERAGE:g})."),
    }


def _band(a: float, pass_pct: float, warn_pct: float) -> str:
    return "PASS" if a <= pass_pct else "WARN" if a <= warn_pct else "FAIL"


def decide(delta_pct: Optional[float], u_pct: Optional[float], pass_pct: float, warn_pct: float) -> Tuple[str, Optional[List[str]]]:
    """Verdict of one Δ with expanded uncertainty U: ``(verdict, verdict_range)``.

    ``verdict_range`` is ``[lowest, highest]`` for an INCONCLUSIVE row, else None. With ``U = 0`` (or
    None) this is the bare band: PASS ≤ ``pass_pct``, WARN ≤ ``warn_pct``, else FAIL.
    """
    if delta_pct is None or not math.isfinite(delta_pct):
        return "N/A", None
    a = abs(delta_pct)
    u = u_pct if (u_pct is not None and math.isfinite(u_pct) and u_pct > 0) else 0.0
    lo, hi = _band(max(a - u, 0.0), pass_pct, warn_pct), _band(a + u, pass_pct, warn_pct)
    if lo == hi:
        return lo, None
    return "INCONCLUSIVE", [lo, hi]


def _range(v: str, rng: Optional[Sequence[str]]) -> Tuple[str, str]:
    if v == "INCONCLUSIVE" and rng and len(rng) == 2:
        return str(rng[0]), str(rng[1])
    return v, v


def combine(items: Iterable[Tuple[str, Optional[Sequence[str]]]]) -> Tuple[str, Optional[List[str]]]:
    """Overall verdict of several rows: the worst one, with uncertainty carried through.

    Each row lies somewhere in ``[lo, hi]`` (a confirmed verdict has ``lo == hi``), so the worst row
    lies between the worst ``lo`` and the worst ``hi``. FAIL anywhere is FAIL; a WARN next to an
    inconclusive PASS..WARN is WARN; PASS next to PASS..WARN is INCONCLUSIVE PASS..WARN. N/A rows do
    not count unless nothing else is there.
    """
    los: List[str] = []
    his: List[str] = []
    for v, rng in items:
        lo, hi = _range(v, rng)
        los.append(lo)
        his.append(hi)
    if not los:
        return "N/A", None
    lo = max(los, key=lambda v: _RANK.get(v, 0))
    hi = max(his, key=lambda v: _RANK.get(v, 0))
    if lo == hi:
        return lo, None
    return "INCONCLUSIVE", [lo, hi]


def verdict_text(v: str, rng: Optional[Sequence[str]] = None) -> str:
    """``PASS`` or ``INCONCLUSIVE (PASS-WARN)``, for logs and reports."""
    if v == "INCONCLUSIVE" and rng:
        return f"INCONCLUSIVE ({rng[0]}–{rng[1]})"
    return v


def switch_spread(switches: Iterable[str], *, calibrated: bool = False) -> Optional[dict]:
    """How far the board model's switch R may be off, as a fraction of it, for the switches routed.

    Returns ``{"frac", "switch", "basis"}`` for the switch with the widest range, or None when no
    routed switch has corner data. ``calibrated``: the board's R values were measured, so only the
    25 -> 85 °C drift is left.
    """
    best: Optional[dict] = None
    for name in sorted(set(switches)):
        c = SWITCH_CORNERS.get(name)
        m = SWITCH_MODELS.get(name)
        if c is None or m is None or m.r_on <= 0:
            continue
        if calibrated:
            frac = c.drift
            basis = (f"{name} measured on this board; up to +{frac * 100:.0f} % more when hot "
                     f"({c.max_25c:g} → {c.high:g} Ω, {c.source})")
        else:
            frac = max(m.r_on - c.low, c.high - m.r_on, 0.0) / m.r_on
            basis = (f"{name} modelled at {m.r_on:g} Ω; a real switch is {c.low:g}-{c.high:g} Ω "
                     f"(±{frac * 100:.0f} %, {c.source})")
        if best is None or frac > best["frac"]:
            best = {"frac": frac, "switch": name, "basis": basis}
    return best


_OPTIONS = re.compile(r"^\s*\.options?\b(.*)$", re.I | re.M)
_RELTOL = re.compile(r"\breltol\s*=\s*(\S+)", re.I)


def deck_reltol(*texts: Optional[str]) -> float:
    """The loosest RELTOL any of the decks sets (ngspice's default when none does)."""
    best = DEFAULT_RELTOL
    for text in texts:
        for m in _OPTIONS.finditer(text or ""):
            for r in _RELTOL.finditer(m.group(1)):
                try:
                    v = float(parse_number(r.group(1)))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(v) and v > 0:
                    best = max(best, v)
    return best


def _comp(source: str, a: float, basis: str, *, n: int = 1) -> dict:
    """A rectangular contribution of half-width ``a`` (``n`` independent ones of that width, summed)."""
    return {"source": source, "half_width_pct": a, "u_pct": math.sqrt(n) * a / _SQRT3,
            "distribution": "rectangular" if n == 1 else f"{n} × rectangular", "basis": basis}


def row_budget(
    delta_pct: Optional[float],
    *,
    board: bool,
    iso_delta_pct: Optional[float] = None,
    has_isolated: bool = False,
    cut: bool = True,
    spread: Optional[Mapping[str, object]] = None,
    corner_deltas: Optional[Mapping[str, Optional[float]]] = None,
    reltol: float = DEFAULT_RELTOL,
    spike: Optional[Mapping[str, object]] = None,
    spike_removed: bool = False,
    whole: Optional[float] = None,
) -> Optional[dict]:
    """Uncertainty budget of one row's Δ (percentage points), or None when there is no Δ.

    ``board``: Δ is the board (matrix) Δ; else the isolated Δ is the one being judged.
    ``iso_delta_pct``/``has_isolated``: the isolated run's Δ for the cut term (board rows only);
    ``cut=False`` where nothing was cut (the recombined design is the whole netlist, rewired).
    ``spread``: :func:`switch_spread` of the switches routed (board rows only).
    ``corner_deltas``: Δ of the board run at the switch corners (``{"typ": .., "hot": ..}``), from
    the opt-in corner runs; replaces the linear ``spread`` estimate when given.
    ``spike``: the row's spike flag; ``spike_removed``: the row's band takes it out.
    ``whole``: the reference value the spike excess is taken relative to.

    Returns ``{"U_pct", "u_c_pct", "k", "components", "missing"}``; ``missing`` names sources that
    apply to the row but could not be estimated (NASA-STD-7009B: say so rather than leave them out).
    """
    if delta_pct is None or not math.isfinite(delta_pct):
        return None
    comps: List[dict] = []
    missing: List[str] = []
    cost = delta_pct
    if board:
        if not cut:
            pass
        elif has_isolated and iso_delta_pct is not None and math.isfinite(iso_delta_pct):
            cost = delta_pct - iso_delta_pct
            if abs(iso_delta_pct) > 0:
                comps.append(_comp("cut", abs(iso_delta_pct),
                                   f"the isolated run is {iso_delta_pct:+.2f} % off the whole design: the cut and "
                                   "replay are only that good, and the board run sits on the same cut"))
        else:
            missing.append("cut")
        good = {k: v for k, v in (corner_deltas or {}).items() if v is not None and math.isfinite(v)}
        frac = float(spread["frac"]) * LINEAR_ALLOWANCE if spread is not None else 0.0  # type: ignore[arg-type]
        a_lin = abs(cost) * frac if spread is not None else None
        if good:
            a = max(abs(v - delta_pct) for v in good.values())
            c = _comp("switch_r", a, "board run again at the switch corners: "
                      + ", ".join(f"{k} {v:+.2f} %" for k, v in good.items()))
            if a_lin is not None:
                c["estimate_half_width_pct"] = a_lin  # what the linear estimate would have said
            comps.append(c)
        elif spread is not None and a_lin:
            comps.append(_comp("switch_r", a_lin, f"the board adds {cost:+.2f} %, scaled by ±{frac * 100:.0f} % "
                               f"(switch range × {LINEAR_ALLOWANCE:g} for effects that do not scale with R): "
                               f"{spread['basis']}"))
    rt = reltol if (reltol and math.isfinite(reltol) and reltol > 0) else DEFAULT_RELTOL
    comps.append(_comp("solver", rt * 100.0, f"ngspice RELTOL {rt:g} on each of the two runs Δ compares", n=2))
    if spike is not None and not spike_removed:
        full, slow = float(spike.get("full_band") or 0.0), float(spike.get("at_limit") or 0.0)  # type: ignore[arg-type]
        if whole is not None and abs(whole) > 0 and full > slow:
            comps.append(_comp("spike", (full - slow) / abs(whole) * 100.0,
                               f"a fast spike in the {spike.get('run', 'board')} run adds {(full - slow) / abs(whole) * 100:.1f} % "
                               "above the 20 MHz limit; the board model has no trace inductance there"))
        else:
            missing.append("spike")
    u_c = math.sqrt(sum(c["u_pct"] ** 2 for c in comps))
    out = {"U_pct": K_COVERAGE * u_c, "u_c_pct": u_c, "k": K_COVERAGE, "components": comps}
    if missing:
        out["missing"] = missing
    return out
