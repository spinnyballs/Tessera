"""Band-limited ripple measurements: the Δ audit's selectable band filter.

A ``.meas tran NAME PP v(node) FROM=.. TO=..`` row reads every nanosecond event and every slow
drift in its window. A scope would not: it has a bandwidth limit (20 MHz is the usual switch) and
AC coupling. ``BandSpec`` gives a row a band, from ``f_lo`` (high-pass corner, removes start-up
drift and settling; None = DC) to ``f_hi`` (low-pass corner, the bandwidth limit; None = no limit),
and :func:`band_measurements` recomputes the row from the full-resolution transient waveform through
that band. Applied the same way to the whole design, isolated and board runs, so their numbers
stay comparable.

Each side is a second-order, critically damped filter (two equal first-order poles) scaled so the
corner is its -3 dB point. The poles are integrated exactly on ngspice's own (uneven) time steps,
treating the input as linear between samples, so nothing is resampled and no event is lost to a
grid. Only PP and RMS of a single vector (``v(node)``, ``i(src)``) with FROM/TO are filtered; other
rows keep ngspice's value.

Two checks run on those rows whatever the band (:func:`inspect_row`):

* **Zero-length rows.** At tight steps ngspice (47 especially) writes several rows at one instant
  holding rejected trial values; its own ``.meas PP`` takes them as data (54-67 mV on a 50 mV
  waveform). The row's full-band value is recomputed without them (``clean``) when the window has any.
* **Fast spikes.** When the full-band PP is more than ``SPIKE_RATIO`` times the PP through a
  ``SPIKE_HZ`` low-pass, the row carries a ``spike`` (when, how wide, both values). Board decks have
  no trace inductance, so content that fast is beyond the board model: the audit flags it for a check
  on the real board instead of trusting it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence

import numpy as np

from .spice_expr import parse_number

#: two equal first-order poles at f / CASCADE2 put the cascade's -3 dB point at f (sqrt(sqrt(2) - 1))
CASCADE2 = math.sqrt(math.sqrt(2.0) - 1.0)
#: settle the filter this many (slowest) time constants before FROM, where the data allows
PREROLL_TAU = 8.0
FILTERED_FUNCS = ("PP", "RMS")
#: a PP row whose full-band value is more than SPIKE_RATIO x its value through a SPIKE_HZ low-pass has a fast spike
SPIKE_HZ = 20e6
SPIKE_RATIO = 1.2

PRESETS: Dict[str, Dict[str, Optional[float]]] = {
    "off": {"f_lo": None, "f_hi": None},
    "scope_20mhz": {"f_lo": None, "f_hi": 20e6},
    "ripple": {"f_lo": 2e3, "f_hi": 20e6},
}


@dataclass(frozen=True)
class BandSpec:
    f_lo: Optional[float] = None
    f_hi: Optional[float] = None

    @property
    def active(self) -> bool:
        return self.f_lo is not None or self.f_hi is not None

    def to_dict(self) -> Dict[str, Optional[float]]:
        return {"f_lo": self.f_lo, "f_hi": self.f_hi}

    def label(self) -> str:
        if not self.active:
            return "full band"
        lo = _hz(self.f_lo) if self.f_lo else "DC"
        hi = _hz(self.f_hi) if self.f_hi else "no limit"
        return f"{lo} to {hi}"

    @classmethod
    def from_dict(cls, d: Optional[Mapping[str, object]]) -> "BandSpec":
        if not d:
            return cls()
        if isinstance(d, str):
            d = PRESETS.get(d, {})
        lo, hi = d.get("f_lo"), d.get("f_hi")
        spec = cls(float(lo) if lo not in (None, 0, "") else None, float(hi) if hi not in (None, 0, "") else None)
        for f in (spec.f_lo, spec.f_hi):
            if f is not None and not (math.isfinite(f) and f > 0):
                raise ValueError("Band corners must be positive frequencies in Hz.")
        if spec.f_lo is not None and spec.f_hi is not None and spec.f_lo >= spec.f_hi:
            raise ValueError("The band's low corner must be below its high corner.")
        return spec


@dataclass(frozen=True)
class BandSettings:
    """The audit-wide band and per-row overrides (row name -> its own band; an inactive band = full band)."""

    default: BandSpec = BandSpec()
    rows: Mapping[str, BandSpec] = None  # type: ignore[assignment]

    def for_row(self, name: str) -> BandSpec:
        rows = self.rows or {}
        return rows.get(name.lower(), self.default)

    @property
    def active(self) -> bool:
        return self.default.active or any(b.active for b in (self.rows or {}).values())

    def to_dict(self) -> dict:
        return {"default": self.default.to_dict(), "rows": {k: v.to_dict() for k, v in (self.rows or {}).items()}}

    @classmethod
    def from_dict(cls, d: Optional[Mapping[str, object]]) -> "BandSettings":
        if not d:
            return cls(BandSpec(), {})
        rows = {str(k).lower(): BandSpec.from_dict(v) for k, v in (d.get("rows") or {}).items()}  # type: ignore[union-attr]
        return cls(BandSpec.from_dict(d.get("default")), rows)  # type: ignore[arg-type]


@dataclass(frozen=True)
class BandRow:
    name: str
    func: str  # PP | RMS
    vector: str  # v(node) | i(src), lower case
    t_from: float
    t_to: float


_MEAS = re.compile(r"^\.meas(?:ure)?\s+tran\s+(\S+)\s+(pp|rms)\s+([vi]\([^(),\s]+\))\s+(.*)$", re.I)
_KV = re.compile(r"\b(from|to)\s*=\s*(\S+)", re.I)


def band_rows(deck_text: str) -> List[BandRow]:
    """The ``.meas`` lines a band can apply to: PP or RMS of one vector over FROM..TO."""
    out: List[BandRow] = []
    for raw in deck_text.splitlines():
        m = _MEAS.match(raw.strip())
        if not m:
            continue
        kv = {k.lower(): parse_number(v) for k, v in _KV.findall(m.group(4))}
        if kv.get("from") is None or kv.get("to") is None or not kv["to"] > kv["from"]:  # type: ignore[operator]
            continue
        out.append(BandRow(m.group(1).lower(), m.group(2).upper(), m.group(3).lower(), float(kv["from"]), float(kv["to"])))  # type: ignore[arg-type]
    return out


def _lowpass(t: np.ndarray, x: np.ndarray, tau: float) -> np.ndarray:
    """First-order low-pass integrated exactly for a piecewise-linear input on uneven steps."""
    n = len(x)
    y = np.empty(n)
    if n == 0:
        return y
    h = np.diff(t)
    a = np.exp(-np.clip(h, 0.0, None) / tau)
    # y_k = x_k - s*tau + (y_{k-1} - x_{k-1} + s*tau) * a,  s = (x_k - x_{k-1}) / h
    with np.errstate(divide="ignore", invalid="ignore"):
        st = np.where(h > 0, np.diff(x) / np.where(h > 0, h, 1.0) * tau, 0.0)
    xs, sts, al = x.tolist(), st.tolist(), a.tolist()
    yk = xs[0]
    out = [yk]
    for k in range(1, n):
        if h[k - 1] <= 0:
            out.append(yk)  # a jump in zero time does not reach a low-pass output
            continue
        yk = xs[k] - sts[k - 1] + (yk - xs[k - 1] + sts[k - 1]) * al[k - 1]
        out.append(yk)
    y[:] = out
    return y


def apply_band(t: np.ndarray, x: np.ndarray, spec: BandSpec) -> np.ndarray:
    """``x`` through the band (second-order each side), starting settled at its first sample."""
    y = np.asarray(x, dtype=float)
    if spec.f_hi is not None:
        tau = CASCADE2 / (2 * math.pi * spec.f_hi)
        y = _lowpass(t, _lowpass(t, y, tau), tau)
    if spec.f_lo is not None:
        tau = 1.0 / (CASCADE2 * 2 * math.pi * spec.f_lo)
        y = y - _lowpass(t, y, tau)
        y = y - _lowpass(t, y, tau)
    return y


def _window(t: np.ndarray, x: np.ndarray, start: float, stop: float):
    """Samples in start..stop with zero-length rows dropped (the last row at an instant is kept).

    Returns ``(t, x, dropped)``; ``dropped`` counts the rows removed inside start..stop.
    """
    keep = (t >= start) & (t <= stop)
    tt, xx = t[keep], x[keep]
    if len(tt) == 0:
        return tt, xx, 0
    last = np.append(np.diff(tt) > 0, True)
    return tt[last], xx[last], int(len(tt) - int(last.sum()))


def _settle_start(row: BandRow, spec: BandSpec) -> float:
    taus = []
    if spec.f_lo is not None:
        taus.append(1.0 / (CASCADE2 * 2 * math.pi * spec.f_lo))
    if spec.f_hi is not None:
        taus.append(CASCADE2 / (2 * math.pi * spec.f_hi))
    return row.t_from - PREROLL_TAU * max(taus, default=0.0)


def _reduce(func: str, yw: np.ndarray, tw: np.ndarray) -> Optional[float]:
    if len(yw) == 0:
        return None
    if func == "PP":
        return float(np.ptp(yw))
    if len(yw) < 2:
        return float(abs(yw[0]))
    # RMS as ngspice computes it: the time-weighted mean square over the window
    return float(math.sqrt(_trapz(yw * yw, tw) / (tw[-1] - tw[0])))


def _banded(t: np.ndarray, x: np.ndarray, row: BandRow, spec: BandSpec):
    """(window times, window values through the band, the same unfiltered) or None."""
    tt, xx, _ = _window(t, x, _settle_start(row, spec), row.t_to)
    if len(tt) < 2:
        return None
    y = apply_band(tt, xx, spec)
    win = tt >= row.t_from
    if not win.any():
        return None
    return tt[win], y[win], xx[win]


def band_value(t: np.ndarray, x: np.ndarray, row: BandRow, spec: BandSpec) -> Optional[float]:
    """The row's PP or RMS over FROM..TO of ``x`` through the band; None when the window has no data."""
    got = _banded(t, x, row, spec)
    return None if got is None else _reduce(row.func, got[1], got[0])


def inspect_row(t: np.ndarray, x: np.ndarray, row: BandRow) -> dict:
    """Full-band checks on one row: ``clean`` and ``dropped`` (zero-length rows), ``spike`` (or None)."""
    out: dict = {"clean": None, "dropped": 0, "spike": None}
    tt, xx, dropped = _window(t, x, row.t_from, row.t_to)
    if dropped:
        out["dropped"] = dropped
        out["clean"] = _reduce(row.func, xx, tt)
    if row.func != "PP" or len(tt) < 3:
        return out
    got = _banded(t, x, row, BandSpec(None, SPIKE_HZ))
    if got is None:
        return out
    tw, y20, xw = got
    full, slow = float(np.ptp(xw)), float(np.ptp(y20))
    if not full > SPIKE_RATIO * slow or full - slow <= 1e-15:
        return out
    r = np.abs(xw - y20)
    k = int(np.argmax(r))
    half = 0.5 * r[k]
    lo = hi = k
    while lo > 0 and r[lo - 1] >= half:
        lo -= 1
    while hi < len(r) - 1 and r[hi + 1] >= half:
        hi += 1
    width = float(tw[hi] - tw[lo])
    if width <= 0:  # one sample: the solver's own step around it
        width = float(min(np.diff(tw[max(k - 1, 0):k + 2]).max(initial=0.0), tw[-1] - tw[0]))
    out["spike"] = {"t": float(tw[k]), "width_s": width, "full_band": full, "at_limit": slow, "limit_hz": SPIKE_HZ}
    return out


def band_measurements(t: np.ndarray, vectors: Mapping[str, np.ndarray], rows: Sequence[BandRow],
                      settings: Optional[BandSettings] = None) -> Dict[str, dict]:
    """Name -> ``{"value", "band", "func", "clean", "dropped", "spike"}`` for each row whose vector exists.

    ``value`` is the row through its band (None when its band is full band); ``clean``, ``dropped`` and
    ``spike`` come from :func:`inspect_row` and are there whatever the band.
    """
    settings = settings or BandSettings()
    out: Dict[str, dict] = {}
    for r in rows:
        if r.vector not in vectors:
            continue
        spec = settings.for_row(r.name)
        x = vectors[r.vector]
        out[r.name] = {"value": band_value(t, x, r, spec) if spec.active else None,
                       "band": spec.to_dict() if spec.active else None, "func": r.func,
                       "unit": "A" if r.vector.startswith("i(") else "V", **inspect_row(t, x, r)}
    return out


def row_checks(name: str, runs: Mapping[str, Optional[Mapping[str, dict]]]) -> dict:
    """What a scorecard row needs from the runs' ``band_measurements``: clean values and one spike.

    ``runs`` maps a run label ("whole", "isolated", "board", ...) to that run's band_measurements.
    Returns ``{"clean": {run: value}, "dropped": {run: n}, "spike": {..., "run": label} or None}``;
    the spike reported is the board's if it has one, else the largest excess.
    """
    clean: Dict[str, float] = {}
    dropped: Dict[str, int] = {}
    spikes = []
    for label, bm in runs.items():
        e = (bm or {}).get(name)
        if not e:
            continue
        if e.get("clean") is not None:
            clean[label], dropped[label] = e["clean"], int(e.get("dropped") or 0)
        if e.get("spike"):
            spikes.append(dict(e["spike"], run=label, unit=e.get("unit", "")))
    spikes.sort(key=lambda s: (s["run"] not in ("board", "recombined"), -(s["full_band"] / max(s["at_limit"], 1e-300))))
    return {"clean": clean, "dropped": dropped, "spike": spikes[0] if spikes else None}


def spike_note(spike: Mapping[str, object], scored: Optional[Mapping[str, Optional[float]]] = None) -> str:
    """One line for a row's spike flag (``scored``: the band the row was scored in, if any)."""
    unit = str(spike.get("unit") or "")

    def fmt(v: float) -> str:
        return _eng(v, unit)
    f_hi = (scored or {}).get("f_hi")
    removed = f_hi is not None and float(f_hi) <= float(spike["limit_hz"])  # type: ignore[arg-type]
    return (f"fast spike in the {spike['run']} run, {_eng(float(spike['width_s']), 's')} wide at "  # type: ignore[arg-type]
            f"{_eng(float(spike['t']), 's')}: full band reads {fmt(float(spike['full_band']))}, "  # type: ignore[arg-type]
            f"{fmt(float(spike['at_limit']))} below {_hz(float(spike['limit_hz']))}"  # type: ignore[arg-type]
            + (" (the band removes it)" if removed else "")
            + ". Board decks have no trace inductance, so this is beyond the board model: "
              "the simulation shows it, check it on the real board")


def _eng(v: float, unit: str) -> str:
    if v == 0 or not math.isfinite(v):
        return f"{v:g} {unit}".strip()
    for exp, pre in ((9, "G"), (6, "M"), (3, "k"), (0, ""), (-3, "m"), (-6, "µ"), (-9, "n"), (-12, "p"), (-15, "f")):
        if abs(v) >= 10 ** exp:
            return f"{v / 10 ** exp:.3g} {pre}{unit}".strip()
    return f"{v:.3g} {unit}".strip()


def _trapz(y: np.ndarray, x: np.ndarray) -> float:
    return float(np.sum((y[1:] + y[:-1]) * np.diff(x)) / 2.0)


def _hz(f: float) -> str:
    for div, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz")):
        if f >= div:
            return f"{f / div:g} {unit}"
    return f"{f:g} Hz"
