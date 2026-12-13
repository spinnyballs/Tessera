"""Golden-reference circuits: hand calculations and the Studio benchmark runner.

The decks live in ``tests/fixtures/golden``. Each one has values we know without a simulator
(textbook formulas, worked below), so a deck can be checked three ways:

1. hand calculation (this module),
2. plain ngspice on the ideal deck (``run_ngspice``),
3. the full Studio path: import as SPICE, map, partition for a board profile, evaluate every
   Sub-CCT with the switch models, recombine on the board (``run_studio``).

``attribute_board_error`` splits the board error of a one-Sub-CCT design into the parts the twin
models (AWG source impedance, switch/path resistance, pin and bus capacitance) by re-running the
generated matrix deck with each one removed in turn.

Used by ``tests/test_golden_circuits.py`` and ``scripts/golden_report.py``; the write-up is
``docs/audit/2026-12/golden-circuits.md``. Nothing here changes product code.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

GOLDEN_DIR = Path(__file__).resolve().parent / "fixtures" / "golden"
LIB = "golden_models.lib"
PROFILES = ("rev1", "tessera-24", "tessera-24-modular", "tessera-24-a4")
VT = 0.0258520  # kT/q at 27 C (ngspice TNOM), V


# ----------------------------------------------------------------------------- hand calculations


def _diode_clip(vpk: float, r: float, is_: float, n: float, rs: float) -> float:
    """Peak voltage across a forward diode fed from ``vpk`` through ``r`` (bisection on KVL)."""
    lo, hi = 0.0, vpk
    for _ in range(200):
        i = (lo + hi) / 2  # current, A (bisection on the current)
        vd = n * VT * math.log(i / is_ + 1) + i * rs
        if vd + i * r > vpk:
            hi = i
        else:
            lo = i
    i = (lo + hi) / 2
    return n * VT * math.log(i / is_ + 1) + i * rs


def _ce_bias(vcc=5.0, r1=33e3, r2=10e3, rc=2.2e3, re=1e3, rl=10e3, is_=6.734e-15, bf=416.4, vaf=74.03) -> dict:
    """Textbook divider-bias CE stage: Thevenin base, IC = IS exp(VBE/VT), IB = IC/BF.

    Ignores the Early effect on the bias point and the ISE/NE base leakage of the model; the
    small-signal gain is -gm (RC || RL || ro) with RE fully bypassed.
    """
    vth = vcc * r2 / (r1 + r2)
    rth = r1 * r2 / (r1 + r2)
    lo, hi = 1e-9, 10e-3
    for _ in range(200):
        ic = (lo + hi) / 2
        vbe = VT * math.log(ic / is_)
        ib = ic / bf
        if vth - ib * rth - vbe - (ic + ib) * re > 0:
            lo = ic
        else:
            hi = ic
    ic = (lo + hi) / 2
    vc = vcc - ic * rc
    ve = ic * (1 + 1 / bf) * re
    ro = (vaf + vc - ve) / ic
    rout = 1 / (1 / rc + 1 / rl + 1 / ro)
    return {"vc": vc, "ve": ve, "ic": ic, "gain": -(ic / VT) * rout}


def _buck_esr_ripple() -> dict:
    """TPS5430 buck of buck_ripple.cir in fixed-frequency PWM (what the datasheet describes)."""
    vin, vout, vd, l, fsw = 24.0, 1.221 * (1 + 30.9 / 10), 0.5, 10e-6, 500e3
    d = (vout + vd) / (vin + vd)
    di = (vin - vout) * d / (l * fsw)
    w = 2 * math.pi * fsw
    z1 = complex(0.080, -1 / (w * 47e-6))
    z2 = complex(0.005, -1 / (w * 10e-6))
    z = z1 * z2 / (z1 + z2)
    return {"vout": vout, "il_pp": di, "ripple_pp": di * abs(z)}


def _pwm_rc(v: float, d: float, period: float, tau: float) -> dict:
    """Steady-state PWM through a single-pole RC: exact exponential solution."""
    a, b, c = math.exp(-d * period / tau), math.exp(-(1 - d) * period / tau), math.exp(-period / tau)
    return {"avg": d * v, "ripple_pp": v * (1 - a) * (1 - b) / (1 - c)}


def _esr_cap_ripple(di: float, d: float, period: float, c: float, esr: float, r_load: float) -> float:
    """Peak-to-peak voltage of a triangular current ``di`` (rise time ``d*period``) into C + ESR.

    v = ESR i + q/C. While ESR C is at least half of the longer switch interval, v is monotonic in
    each interval, so the extremes sit on the current corners, where the capacitive part cancels:
    the ripple is di x ESR (in parallel with the load, which takes its share of the ripple current).
    """
    assert esr * c >= max(d, 1 - d) * period / 2, "not ESR-dominated: the formula does not apply"
    return di * esr * r_load / (esr + r_load)


_BUCK_ESR_DI = (12 - 5) * (5 / 12) / (22e-6 * 200e3)


@dataclass(frozen=True)
class Metric:
    name: str  # the deck's .meas name
    hand: float
    #: ngspice must land within this many % of the hand value (formula error + model detail)
    tol_pct: float
    formula: str
    #: when set, ngspice is known NOT to match the hand value; the reason (a finding)
    ngspice_gap: Optional[str] = None


@dataclass(frozen=True)
class Circuit:
    name: str
    title: str
    metrics: Tuple[Metric, ...]
    #: the slowest decks (switching converters) only run with --run-slow
    slow: bool = False

    @property
    def path(self) -> Path:
        return GOLDEN_DIR / f"{self.name}.cir"

    def files(self) -> Dict[str, str]:
        f = {self.path.name: self.path.read_text(encoding="utf-8")}
        if f".include {LIB}" in f[self.path.name]:
            f[LIB] = (GOLDEN_DIR / LIB).read_text(encoding="utf-8")
        return f


_SQ2 = 1 / math.sqrt(2)
_CE = _ce_bias()
_BUCK = _buck_esr_ripple()
_CLIP = _diode_clip(5.0, 1e3, 2.52e-9, 1.752, 0.568)
_F555 = 1 / (math.log(2) * (1e3 + 2 * 10e3) * 10e-9)
_INA_G = 1 + 2 * 10e3 / 2.2e3
_INA_EPS = 10.01e3 / 10e3 - 1
_PWM = _pwm_rc(3.3, 0.4, 100e-6, 1e-3)
_SCHMITT_HI = (2.5 * 100e3 + 4.98 * 10e3) / 110e3
_SCHMITT_LO = (2.5 * 100e3 + 0.02 * 10e3) / 110e3

GOLDEN: Tuple[Circuit, ...] = (
    Circuit("rc_lowpass", "RC low-pass, 1 k / 159 nF (fc = 1 kHz)", (
        Metric("gain", _SQ2, 0.1, "|H(fc)| = 1/sqrt(2)"),
        Metric("phase_deg", -45.0, 0.5, "arg H(fc) = -45 deg"),
    )),
    Circuit("rc_lowpass_10k", "RC low-pass, 10 k / 15.9 nF (fc = 1 kHz)", (
        Metric("gain", _SQ2, 0.1, "|H(fc)| = 1/sqrt(2)"),
        Metric("phase_deg", -45.0, 0.5, "arg H(fc) = -45 deg"),
    )),
    Circuit("rc_highpass", "RC high-pass, 159 nF / 1 k (fc = 1 kHz)", (
        Metric("gain", _SQ2, 0.1, "|H(fc)| = 1/sqrt(2)"),
        Metric("phase_deg", 45.0, 0.5, "arg H(fc) = +45 deg"),
    )),
    Circuit("rlc_series", "Series RLC, 10 mH / 100 nF / 31.6 ohm (f0 = 5.03 kHz, Q = 10)", (
        Metric("gain_r", 1.0, 0.1, "at f0 the L and C cancel: |I| R = Vin"),
        Metric("q", math.sqrt(10e-3 / 100e-9) / 31.62, 0.2, "Q = sqrt(L/C)/R = |V_C/Vin| at f0"),
    )),
    Circuit("divider_loaded", "10 k / 10 k divider with a 10 k load", (
        Metric("vout", 5 / 3, 0.01, "5 V x (10k||10k)/(10k + 10k||10k)"),
        Metric("iload", -5 / 15e3, 0.01, "I = 5 V / 15 k (into the source)"),
    )),
    Circuit("opamp_inverting", "Inverting amp, OPA172, gain -10", (
        Metric("gain", -10.0, 0.1, "-Rf/Rin"),
        Metric("gain_at_bw", _SQ2, 1.0, "|A(f)|/|A0| = 1/sqrt(2) at GBW/(1 + Rf/Rin)"),
    )),
    Circuit("opamp_noninverting", "Non-inverting amp, OPA172, gain 11", (
        Metric("gain", 11.0, 0.1, "1 + Rf/Rg"),
        Metric("gain_at_bw", _SQ2, 1.0, "1/sqrt(2) at GBW/(1 + Rf/Rg)"),
    )),
    Circuit("sallen_key_lp", "Sallen-Key low-pass, Butterworth, f0 = 1.125 kHz", (
        Metric("gain", _SQ2, 0.1, "|H(f0)| = Q = 1/sqrt(2)"),
        Metric("phase_deg", -90.0, 0.5, "arg H(f0) = -90 deg"),
    )),
    Circuit("filter_chain", "4th-order Butterworth + x2 + x(-1) (four op-amp loops)", (
        Metric("out_avg", -0.2, 0.2, "H(0) = -2 on the 0.1 V offset"),
        Metric("gain_f0", math.sqrt(2), 0.2, "|H(f0)| = 2/sqrt(2)"),
        Metric("s2_pp", _SQ2, 0.2, "4th-order Butterworth at f0: 1/sqrt(2) of 1 V pp"),
    )),
    Circuit("ina_3opamp", "Three-op-amp INA, G = 10.09, 0.1 % resistor mismatch", (
        Metric("gain", _INA_G, 0.1, "(1 + 2R/Rg)(R3/R2)"),
        Metric("cmrr_db", 20 * math.log10(_INA_G * (2 + _INA_EPS) / _INA_EPS), 0.1,
               "20 log(G / Acm), Acm = e/(2 + e) from the 0.1 % resistor"),
    )),
    Circuit("diode_clipper", "1N4148 anti-parallel clipper behind 1 k", (
        Metric("vmax", _CLIP, 0.5, "Shockley + RS, solved for 5 V peak through 1 k"),
        Metric("vmin", -_CLIP, 0.5, "symmetric"),
    )),
    Circuit("bjt_ce_bias", "2N3904 common-emitter, divider bias, RE bypassed", (
        Metric("vc", _CE["vc"], 2.0, "VCC - IC RC, IC from Thevenin base + IS exp(VBE/VT)"),
        Metric("ic", _CE["ic"], 5.0, "same; model ISE leakage and Early effect not in the hand calc"),
        Metric("gain", _CE["gain"], 10.0, "-gm (RC || RL || ro); RE bypass cap and RB ignored"),
    )),
    Circuit("ne555_astable", "555 astable, 1 k / 10 k / 10 nF", (
        Metric("freq", _F555, 2.0, "1/(ln2 (RA + 2 RB) C)"),
        Metric("duty", 11 / 21, 2.0, "(RA + RB)/(RA + 2 RB)"),
    )),
    Circuit("counter4", "4-bit ripple counter (XSPICE), 1 MHz clock", (
        Metric("f0", 500e3, 0.01, "f_clk / 2"),
        Metric("f3", 62.5e3, 0.01, "f_clk / 16"),
    )),
    Circuit("buck_openloop", "Textbook synchronous buck 12 V -> 5 V, open loop", (
        Metric("vout", 5.0, 0.2, "D Vin"),
        Metric("il_pp", (12 - 5) * (5 / 12) / (22e-6 * 200e3), 0.5, "(Vin - Vout) D/(L f)"),
        Metric("ripple_pp", (12 - 5) * (5 / 12) / (22e-6 * 200e3) / (8 * 200e3 * 47e-6), 1.0, "dI/(8 f C)"),
    ), slow=True),
    Circuit("buck_ripple", "TPS5430 buck 24 V -> 5 V, 1 A (the Studio tile model)", (
        Metric("vout", _BUCK["vout"], 1.0, "1.221 V (1 + 30.9k/10k)",
               ngspice_gap="the TPS5430 macro regulates by pulse skipping: Vout sits ~1.5 % low"),
        Metric("il_pp", _BUCK["il_pp"], 10.0, "(Vin - Vout) D/(L f), D = (Vout + Vd)/(Vin + Vd)",
               ngspice_gap="pulse skipping: inductor ripple ~2.3x the fixed-PWM value"),
        Metric("ripple_pp", _BUCK["ripple_pp"], 25.0, "dI |Z_C(fsw)| of 47 uF/80 mOhm || 10 uF/5 mOhm",
               ngspice_gap="pulse skipping: output ripple ~7x the fixed-PWM value"),
    ), slow=True),
    # ---- switching ripple and dynamic behaviour (docs/audit/2026-12/ripple-stress.md)
    Circuit("pwm_rc_ripple", "PWM through an RC filter, 10 k / 100 nF, 10 kHz, D = 0.4", (
        Metric("vavg", _PWM["avg"], 0.1, "D V"),
        Metric("ripple_pp", _PWM["ripple_pp"], 0.2, "V (1 - e^(-DT/tau)) (1 - e^(-(1-D)T/tau)) / (1 - e^(-T/tau))"),
    )),
    Circuit("pwm_rc_ripple_1k", "The same filter at 1 k / 1 uF (path resistance shows)", (
        Metric("vavg", _PWM["avg"], 0.1, "D V"),
        Metric("ripple_pp", _PWM["ripple_pp"], 0.2, "same exact formula, tau = 1 ms"),
    )),
    Circuit("pulsed_load_bank", "220 uF / 120 mOhm bulk cap feeding a 0.2 A, 25 kHz chopped load", (
        Metric("vavg", 20 - 100 * 0.2 * 0.4, 0.1, "Vs - Rs I D"),
        Metric("ripple_pp", 0.2 * 0.12 + 0.2 * 0.4 * 0.6 * 40e-6 / 220e-6, 0.5, "I ESR + I D (1 - D) T / C"),
    )),
    Circuit("buck_esr_ripple", "Open-loop buck 12 V -> 5 V, 47 uF with 50 mOhm ESR (ESR-dominated ripple)", (
        Metric("vout", 5.0, 0.2, "D Vin"),
        Metric("il_pp", _BUCK_ESR_DI, 0.5, "(Vin - Vout) D/(L f)"),
        Metric("ripple_pp", _esr_cap_ripple(_BUCK_ESR_DI, 5 / 12, 5e-6, 47e-6, 0.05, 5.0), 1.0, "dI (ESR || Rload)"),
    )),
    Circuit("boost_openloop", "Open-loop synchronous boost 5 V -> 10 V, 0.5 A", (
        Metric("vout", 10.0, 0.2, "Vin/(1 - D)"),
        Metric("il_pp", 5 * 0.5 / (100e-6 * 200e3), 0.5, "Vin D/(L f)"),
        Metric("ripple_pp", 0.5 * 0.5 / (200e3 * 22e-6), 1.0, "Iout D/(f C)"),
    )),
    Circuit("opamp_slew", "OPA172 follower: 4 V step (slew) and 20 mV step (bandwidth)", (
        Metric("slew_v_per_us", 10.0, 1.0, "SR = 10 V/us between 20 % and 80 % of the step"),
        Metric("t_rise", math.log(9) / (2 * math.pi * 10e6), 1.0, "ln 9 / (2 pi GBW), one pole"),
    )),
    Circuit("schmitt_trigger", "Inverting Schmitt trigger, OPA172, 100 k / 10 k to a 2.5 V reference", (
        Metric("vth_hi", _SCHMITT_HI, 0.2, "(Vref R2 + Voh R1)/(R1 + R2)"),
        Metric("vth_lo", _SCHMITT_LO, 0.2, "(Vref R2 + Vol R1)/(R1 + R2)"),
        Metric("hyst", _SCHMITT_HI - _SCHMITT_LO, 1.0, "(Voh - Vol) R1/(R1 + R2)"),
    )),
)

BY_NAME = {c.name: c for c in GOLDEN}


def pct(got: Optional[float], ref: float) -> Optional[float]:
    if got is None:
        return None
    if ref == 0:
        return got * 100.0
    return (got - ref) / abs(ref) * 100.0


# ----------------------------------------------------------------------------- runners


def run_ngspice(c: Circuit, timeout_s: float = 600) -> Dict[str, Optional[float]]:
    from virtual_bench.deck_runner import run_deck

    return dict(run_deck(c.path.name, c.files(), timeout_s=timeout_s)["measurements"])  # type: ignore[arg-type]


def _setup(c: Circuit, profile: str, loop_local: bool = True):
    from virtual_bench.design_ir import parse_spice_design
    from virtual_bench.design_map import map_design
    from virtual_bench.partitioner import partition_design
    from virtual_bench.spec import build_board_spec

    design = parse_spice_design(c.path.name, c.files())
    dmap = map_design(design)
    spec = build_board_spec(profile)
    return dmap, spec, partition_design(dmap, spec, loop_local=loop_local)


@dataclass
class StudioResult:
    circuit: str
    profile: str
    loop_local: bool
    feasible: bool
    subccts: int = 0
    classes: Dict[str, int] = field(default_factory=dict)
    issues: List[str] = field(default_factory=list)
    sim_links: List[str] = field(default_factory=list)
    #: .meas -> value on the board (recombined, matrix mode)
    board: Dict[str, Optional[float]] = field(default_factory=dict)
    #: .meas -> worst |isolated - whole| % over the Sub-CCTs (does the cut itself hold?)
    iso_delta: Dict[str, float] = field(default_factory=dict)
    #: .meas -> worst per-Sub-CCT matrix Δ % (what the Δ-audit panel shows)
    audit_delta: Dict[str, float] = field(default_factory=dict)
    eval_verdict: str = "N/A"
    recombine_verdict: str = "N/A"
    attribution: Dict[str, Dict[str, Optional[float]]] = field(default_factory=dict)
    elapsed_s: float = 0.0
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def run_studio(c: Circuit, profile: str, *, loop_local: bool = True, evaluate: bool = True,
               attribute: bool = True, timeout_s: float = 900) -> StudioResult:
    """The full Studio path for one circuit on one board profile."""
    import time
    from collections import Counter

    from virtual_bench.recombine import recombine
    from virtual_bench.subcct_eval import evaluate_partition

    t0 = time.perf_counter()
    dmap, spec, part = _setup(c, profile, loop_local)
    res = StudioResult(c.name, profile, loop_local, bool(part.feasible), len(part.subccts))
    res.classes = dict(Counter(p.cls for p in dmap.parts))
    res.issues = [i["message"] for i in part.to_dict().get("issues", [])]
    for sc in part.subccts:
        for s in getattr(sc.placement, "sim_links", []) if sc.placement is not None else []:
            res.sim_links.append(f"{sc.name}: {s.get('ref') or s.get('net')}: {s['reason']}")
    if not part.feasible:
        res.elapsed_s = round(time.perf_counter() - t0, 1)
        return res
    try:
        if evaluate:
            ev = evaluate_partition(dmap, spec, part, timeout_s=timeout_s)
            res.eval_verdict = ev["verdict"]
            for sc in ev["subccts"]:
                for r in sc["rows"]:
                    if r.get("kind") != "meas" or r.get("verdict") == "N/A":
                        continue
                    if r.get("iso_delta_pct") is not None:
                        res.iso_delta[r["label"]] = max(res.iso_delta.get(r["label"], 0.0), abs(r["iso_delta_pct"]))
                    if r.get("delta_pct") is not None:
                        res.audit_delta[r["label"]] = max(res.audit_delta.get(r["label"], 0.0), abs(r["delta_pct"]))
        rc = recombine(dmap, spec, part, timeout_s=timeout_s)
        res.recombine_verdict = rc["verdict"]
        res.board = {r["label"]: r["recombined"] for r in rc["rows"]}
        if attribute and len(part.subccts) == 1:
            res.attribution = attribute_board_error(dmap, spec, part, [m.name for m in c.metrics], timeout_s)
    except Exception as e:  # noqa: BLE001 - reported, the benchmark keeps going
        res.error = f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"
    res.elapsed_s = round(time.perf_counter() - t0, 1)
    return res


# ----------------------------------------------------------------------------- error attribution

_SUBCKT = re.compile(r"^\.subckt\s+(\S+)", re.I)


def strip_board(deck: str, *, awg: bool = False, switch_r: bool = False, cap: bool = False) -> str:
    """Remove modelled board effects from a generated matrix deck (test-side only).

    ``awg``: the 50 ohm AWG/instrument tap resistors (``R_TAP*``) -> 1 mOhm.
    ``switch_r``: every resistor inside the ``tessera_*`` interconnect subcircuits -> 1 mOhm.
    ``cap``: every capacitor inside them -> 1 aF.
    """
    out = []
    inside = False
    for ln in deck.splitlines():
        m = _SUBCKT.match(ln)
        if m:
            inside = m.group(1).lower().startswith("tessera_")
        elif ln.lower().startswith(".ends"):
            out.append(ln)
            inside = False
            continue
        toks = ln.split()
        if toks and len(toks) >= 4:
            head = toks[0].upper()
            if awg and head.startswith("R_TAP"):
                ln = " ".join(toks[:3] + ["1m"] + toks[4:])
            elif inside and switch_r and head.startswith("R"):
                ln = " ".join(toks[:3] + ["1m"] + toks[4:])
            elif inside and cap and head.startswith("C"):
                ln = " ".join(toks[:3] + ["1e-18"] + toks[4:])
        out.append(ln)
    return "\n".join(out) + "\n"


def attribute_board_error(dmap, spec, part, metrics: Sequence[str], timeout_s: float = 900) -> Dict[str, Dict[str, Optional[float]]]:
    """Value of each metric with the board effects removed one after another.

    Returns ``{"matrix": {...}, "no_awg": {...}, "no_awg_r": {...}, "no_board": {...}, "ideal": {...}}``.
    The steps between them are the error caused by the AWG impedance, the switch/path
    resistance and the pin/bus capacitance; what is left between ``no_board`` and ``ideal``
    is pipeline or model behaviour, not the board.
    """
    from virtual_bench.deck_runner import run_deck
    from virtual_bench.subcct_deck import build_subcct_deck

    sc = part.subccts[0]
    matrix = build_subcct_deck(dmap, spec, sc, mode="matrix").text
    ideal = build_subcct_deck(dmap, spec, sc, mode="ideal").text
    variants = {
        "matrix": matrix,
        "no_awg": strip_board(matrix, awg=True),
        "no_awg_r": strip_board(matrix, awg=True, switch_r=True),
        "no_board": strip_board(matrix, awg=True, switch_r=True, cap=True),
        "ideal": ideal,
    }
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for k, text in variants.items():
        r = run_deck(f"{k}.cir", {f"{k}.cir": text}, timeout_s=timeout_s)
        out[k] = {m: r["measurements"].get(m) for m in metrics}  # type: ignore[union-attr]
    return out
