"""Bench supply model: CV/CC source, soft start, and expected-transient rules.

The board's ``VIN_PWR`` feed comes from a lab-style supply that works in constant voltage
(CV) until the load asks for more than its current limit, then holds the current at the
limit (CC) and lets the voltage rise more slowly. At energize the supply charges the input
capacitance of every Power-zone tile, so a large bulk capacitor or a fast ramp drives it
into CC for a moment: the inrush that a real supply or eFuse would clamp or trip on.

Two bench settings change that, without touching the circuit:

- **Soft start:** ramp the output over ``ramp_ms`` (1-20 ms) instead of the supply's
  natural slew (``hard_ramp_ms``).
- **Expected transients:** a rule that a target (the supply, a bay, or a net) may sit in
  current limit for at most ``max_cc_ms`` inside a time window after energize. Inside the
  rule the event is a warning (``EXPECTED_TRANSIENT``); longer than that, or outside the
  window, or with no rule, it trips (``SUPPLY_OCP_TRIP`` / ``EFUSE_TRIP``) and the bench
  refuses to energize, like a supply's OCP timeout or an eFuse.

The power-up model is a deliberately small lumped one: an ideal CV/CC source charging one
capacitance (``bulk_cap_uf`` plus each powered tile's ``input_cap_uf``) with a resistive
steady load (``steady_load_a`` at the set voltage). Each Power bay's eFuse sees its share
of the capacitor charging current plus its share of the steady load.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

SOFT_START_MIN_MS: float = 1.0
SOFT_START_MAX_MS: float = 20.0
SUPPLY_MAX_A: float = 10.0
SUPPLY_TARGET = "SUPPLY"


@dataclass
class ExpectedTransient:
    """A known, allowed overcurrent: ``target`` may be in current limit for up to
    ``max_cc_ms`` (continuous) inside ``[window_start_ms, window_end_ms]`` after energize."""

    name: str
    target: str = SUPPLY_TARGET
    max_cc_ms: float = 2.0
    window_start_ms: float = 0.0
    window_end_ms: float = 10.0
    reason: str = ""

    def validate(self) -> None:
        if not self.name.strip():
            raise ValueError("Expected transient needs a name.")
        for label, val in (("max_cc_ms", self.max_cc_ms), ("window_start_ms", self.window_start_ms),
                           ("window_end_ms", self.window_end_ms)):
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(f"Expected transient '{self.name}': {label} must be a finite value >= 0.")
        if self.window_end_ms <= self.window_start_ms:
            raise ValueError(f"Expected transient '{self.name}': window_end_ms must be after window_start_ms.")
        if self.max_cc_ms > self.window_end_ms - self.window_start_ms:
            raise ValueError(f"Expected transient '{self.name}': max_cc_ms is longer than its window.")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ExpectedTransient":
        et = cls(
            name=str(data["name"]),
            target=str(data.get("target", SUPPLY_TARGET)),
            max_cc_ms=float(data.get("max_cc_ms", 2.0)),
            window_start_ms=float(data.get("window_start_ms", 0.0)),
            window_end_ms=float(data.get("window_end_ms", 10.0)),
            reason=str(data.get("reason", "")),
        )
        et.validate()
        return et


@dataclass
class SupplySettings:
    """Bench supply feeding ``VIN_PWR``. Saved with the project; not part of the circuit.

    Its voltage is the Power bays' ``VIN_PWR`` rail setpoint (the highest one).
    """

    current_limit_a: float = 5.0
    soft_start: bool = False
    ramp_ms: float = 5.0
    #: Output slew with soft start off (a supply switching on, or a hot-plug).
    hard_ramp_ms: float = 0.5
    #: Capacitance on the supply output outside the tiles (cabling, board bulk), in uF.
    bulk_cap_uf: float = 0.0
    #: Expected steady draw from VIN_PWR at ``voltage_v``, in A.
    steady_load_a: float = 0.2
    expected_transients: List[ExpectedTransient] = field(default_factory=list)

    def validate(self) -> None:
        checks = (
            ("current_limit_a", self.current_limit_a, 0.01, SUPPLY_MAX_A),
            ("ramp_ms", self.ramp_ms, SOFT_START_MIN_MS, SOFT_START_MAX_MS),
            ("hard_ramp_ms", self.hard_ramp_ms, 0.01, SOFT_START_MAX_MS),
            ("bulk_cap_uf", self.bulk_cap_uf, 0.0, 100_000.0),
            ("steady_load_a", self.steady_load_a, 0.0, SUPPLY_MAX_A),
        )
        for label, val, lo, hi in checks:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                raise ValueError(f"Supply {label} must be a finite number.")
            if not lo <= float(val) <= hi:
                raise ValueError(f"Supply {label}={val} is outside [{lo}, {hi}].")
        names = [et.name for et in self.expected_transients]
        if len(names) != len(set(names)):
            raise ValueError("Expected transient names must be unique.")
        for et in self.expected_transients:
            et.validate()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["expected_transients"] = [et.to_dict() for et in self.expected_transients]
        return d

    @classmethod
    def from_dict(cls, data: dict, base: Optional["SupplySettings"] = None) -> "SupplySettings":
        """Build settings from a (possibly partial) dict, keeping ``base`` values for missing keys."""
        cur = (base or cls()).to_dict()
        for k in ("current_limit_a", "ramp_ms", "hard_ramp_ms", "bulk_cap_uf", "steady_load_a"):
            if data.get(k) is not None:
                cur[k] = float(data[k])
        if data.get("soft_start") is not None:
            cur["soft_start"] = bool(data["soft_start"])
        ets = data.get("expected_transients", cur["expected_transients"])
        s = cls(
            current_limit_a=cur["current_limit_a"],
            soft_start=cur["soft_start"],
            ramp_ms=cur["ramp_ms"],
            hard_ramp_ms=cur["hard_ramp_ms"],
            bulk_cap_uf=cur["bulk_cap_uf"],
            steady_load_a=cur["steady_load_a"],
            expected_transients=[ExpectedTransient.from_dict(e) for e in ets],
        )
        s.validate()
        return s

    @property
    def effective_ramp_ms(self) -> float:
        return self.ramp_ms if self.soft_start else self.hard_ramp_ms


@dataclass
class OvercurrentEvent:
    """A continuous stretch where ``target`` was in current limit."""

    target: str
    start_ms: float
    end_ms: float
    peak_a: float
    limit_a: float

    @property
    def duration_ms(self) -> float:
        return self.end_ms - self.start_ms

    def to_dict(self) -> dict:
        d = asdict(self)
        d["duration_ms"] = round(self.duration_ms, 4)
        return d


def _intervals(ts: Sequence[float], flags: Sequence[bool]) -> List[Tuple[int, int]]:
    out: List[Tuple[int, int]] = []
    start: Optional[int] = None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(flags) - 1))
    return out


def simulate_power_up(
    settings: SupplySettings,
    v_set: float,
    bay_caps_uf: Dict[str, float],
    bay_ocp_a: Dict[str, float],
    duration_ms: Optional[float] = None,
    dt_ms: float = 0.002,
    n_plot: int = 240,
) -> dict:
    """Simulate the supply output from 0 V to ``v_set`` (the VIN_PWR setpoint) at energize.

    ``bay_caps_uf`` maps each powered Power bay to the input capacitance its tile adds;
    ``bay_ocp_a`` maps the same bays to their eFuse limit. Returns peak current, time in
    CC, overcurrent events for the supply and each bay, and a decimated waveform.
    """
    v_set = float(v_set)
    i_lim = float(settings.current_limit_a)
    ramp_s = settings.effective_ramp_ms * 1e-3
    c_bays = {b: max(0.0, c) * 1e-6 for b, c in bay_caps_uf.items()}
    c_total = settings.bulk_cap_uf * 1e-6 + sum(c_bays.values())
    c_total = max(c_total, 1e-9)
    r_load = v_set / settings.steady_load_a if settings.steady_load_a > 0 else math.inf
    n_bays = max(1, len(c_bays))

    if duration_ms is None:
        # long enough to finish the ramp, ride out a CC stretch, and settle
        t_cc_est = c_total * v_set / max(i_lim - settings.steady_load_a, 1e-3)
        duration_ms = max(2.0 * settings.effective_ramp_ms, 1e3 * t_cc_est) + 2.0
    dt = dt_ms * 1e-3
    n = int(math.ceil(duration_ms * 1e-3 / dt)) + 1

    ts: List[float] = []
    vs: List[float] = []
    i_sup: List[float] = []
    i_dem: List[float] = []
    cc: List[bool] = []
    bay_i: Dict[str, List[float]] = {b: [] for b in c_bays}
    v = 0.0
    for k in range(n):
        t = k * dt
        v_target = v_set * min(1.0, (t + dt) / ramp_s) if ramp_s > 0 else v_set
        i_res = v / r_load
        i_need = c_total * max(v_target - v, 0.0) / dt + i_res
        in_cc = i_need > i_lim
        i_out = i_lim if in_cc else i_need
        i_cap = i_out - i_res
        ts.append(t * 1e3)
        vs.append(v)
        i_sup.append(i_out)
        # what the load would draw if the output followed the ramp unlimited
        ramping = ramp_s > 0 and t < ramp_s
        i_dem.append((c_total * v_set / ramp_s if ramping else 0.0) + v_target / r_load)
        cc.append(in_cc)
        for b, cb in c_bays.items():
            bay_i[b].append(i_cap * cb / c_total + i_res / n_bays)
        v = min(v_target, v + i_cap * dt / c_total) if in_cc else v_target

    events: List[OvercurrentEvent] = []
    for a, b in _intervals(ts, cc):
        events.append(OvercurrentEvent(SUPPLY_TARGET, ts[a], ts[b], max(i_dem[a:b + 1]), i_lim))
    for bay, series in bay_i.items():
        lim = bay_ocp_a.get(bay, math.inf)
        for a, b in _intervals(ts, [x > lim + 1e-9 for x in series]):
            events.append(OvercurrentEvent(bay, ts[a], ts[b], max(series[a:b + 1]), lim))

    step = max(1, len(ts) // n_plot)
    v_good = next((t for t, vv in zip(ts, vs) if vv >= 0.95 * v_set), None)
    return {
        "supply_v": v_set,
        "current_limit_a": i_lim,
        "soft_start": settings.soft_start,
        "ramp_ms": round(settings.effective_ramp_ms, 4),
        "load_cap_uf": round(c_total * 1e6, 3),
        "steady_load_a": settings.steady_load_a,
        "peak_a": round(max(i_sup), 4),
        "peak_demand_a": round(max(i_dem), 4),
        "cc_ms": round(sum(e.duration_ms for e in events if e.target == SUPPLY_TARGET), 4),
        "t_95pct_ms": round(v_good, 4) if v_good is not None else None,
        "bay_peak_a": {b: round(max(s), 4) for b, s in bay_i.items()},
        "events": [e.to_dict() for e in events],
        "waveform": {
            "t_ms": [round(x, 4) for x in ts[::step]],
            "v": [round(x, 4) for x in vs[::step]],
            "i_a": [round(x, 4) for x in i_sup[::step]],
        },
        "_events": events,
    }


def evaluate_transients(
    events: Sequence[OvercurrentEvent],
    expected: Sequence[ExpectedTransient],
    net_bays: Optional[Dict[str, Sequence[str]]] = None,
) -> Tuple[List[dict], List[dict]]:
    """Split overcurrent events into allowed warnings and trips.

    A rule matches an event when its target is the event's target, or a net whose
    endpoints include the event's bay (``net_bays``). The event must fit entirely inside
    the rule's window and last no longer than ``max_cc_ms``.
    """
    net_bays = net_bays or {}
    warnings: List[dict] = []
    errors: List[dict] = []
    for ev in events:
        rules = [
            et for et in expected
            if et.target == ev.target or ev.target in net_bays.get(et.target, ())
        ]
        ok = next(
            (et for et in rules
             if ev.start_ms >= et.window_start_ms - 1e-9
             and ev.end_ms <= et.window_end_ms + 1e-9
             and ev.duration_ms <= et.max_cc_ms + 1e-9),
            None,
        )
        what = "supply" if ev.target == SUPPLY_TARGET else f"bay {ev.target} eFuse"
        desc = (
            f"{what} in current limit for {ev.duration_ms:.2f} ms "
            f"({ev.start_ms:.2f}-{ev.end_ms:.2f} ms after energize, peak demand {ev.peak_a:.2f} A, "
            f"limit {ev.limit_a:.2f} A)"
        )
        bay_id = None if ev.target == SUPPLY_TARGET else ev.target
        if ok is not None:
            warnings.append({
                "code": "EXPECTED_TRANSIENT",
                "severity": "WARNING",
                "bay_id": bay_id,
                "net_name": None,
                "message": f"Expected transient '{ok.name}': {desc}; allowed up to {ok.max_cc_ms:g} ms "
                           f"in {ok.window_start_ms:g}-{ok.window_end_ms:g} ms.",
                "transient": ok.name,
                "event": ev.to_dict(),
            })
        else:
            if rules:
                r = rules[0]
                why = (f"exceeds expected transient '{r.name}' (max {r.max_cc_ms:g} ms in "
                       f"{r.window_start_ms:g}-{r.window_end_ms:g} ms)")
            else:
                why = "no expected-transient rule covers it"
            errors.append({
                "code": "SUPPLY_OCP_TRIP" if ev.target == SUPPLY_TARGET else "EFUSE_TRIP",
                "severity": "ERROR",
                "bay_id": bay_id,
                "net_name": None,
                "message": f"Trip: {desc}; {why}. Enable soft start, raise the limit, or mark it expected.",
                "event": ev.to_dict(),
            })
    return warnings, errors
