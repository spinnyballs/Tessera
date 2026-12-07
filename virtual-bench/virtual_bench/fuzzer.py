"""Subcircuit 2-port impedance-corrected co-simulation and target-agnostic adaptive ngspice fuzzer.

All sweeps are batched into minimal ``ngspice`` subprocess calls for Phase 0.6 GUI responsiveness.
Production ``run_adaptive_fuzzer()`` uses purely curvature/gradient-driven active acquisition
with zero hardcoded target leakage and no hidden ground-truth oracle; ``benchmark_adaptive_fuzzer()``
wraps it with batched 60-point dense reference and uniform baselines for evaluation.
"""

from __future__ import annotations

import math
from typing import Dict, List, Sequence, Tuple

import numpy as np

from .spice_sim import _run_ngspice_deck


def characterize_and_cosim() -> dict:
    """Compare Naive Unloaded Capture-and-Replay vs. 2-Port Impedance-Corrected Co-Simulation.

    Executes Stage A (1 MOhm open-circuit & 2 kOhm cal load), Stage B (Z_in & H_B), and the
    simultaneous two-stage ground-truth circuit in a single batched ``ngspice`` ``.ac`` run.
    """
    r_scope = 1e6
    r_cal = 2000.0
    r_sense = 1000.0

    deck = f"""* Batched 2-Port Impedance-Corrected Co-Simulation (All 4 Networks in 1 AC Run)
* --- Network 1: Stage A with 1 MOhm Scope Load ---
V_a1 a1_in 0 DC 0 AC 1
E_a1 a1_core 0 a1_in 0 2.0
R_a1_out a1_core a1_out 1200
C_a1_out a1_out 0 100p
R_a1_load a1_out 0 {r_scope:.6g}

* --- Network 2: Stage A with 2 kOhm ELOAD Calibration Load ---
V_a2 a2_in 0 DC 0 AC 1
E_a2 a2_core 0 a2_in 0 2.0
R_a2_out a2_core a2_out 1200
C_a2_out a2_out 0 100p
R_a2_load a2_out 0 {r_cal:.6g}

* --- Network 3: Stage B Input Impedance & Transfer Characterization ---
V_b b_awg 0 DC 0 AC 1
R_b_sense b_awg b_in {r_sense:.6g}
R_b_in b_in 0 4700
C_b_in b_in 0 120p
E_b_buf b_core 0 b_in 0 1.0
R_b_f b_core b_out 200
C_b_f b_out 0 1n

* --- Network 4: True Simultaneous Two-Stage Circuit (Stage A -> Stage B) ---
V_c c_in 0 DC 0 AC 1
E_c_amp c_core 0 c_in 0 2.0
R_c_out_a c_core c_ab 1200
C_c_out_a c_ab 0 100p
R_c_in_b c_ab 0 4700
C_c_in_b c_ab 0 120p
E_c_buf c_bcore 0 c_ab 0 1.0
R_c_b c_bcore c_out 200
C_c_b c_out 0 1n

.control
set wr_singlescale
set wr_vecnames
ac dec 20 1k 2Meg
let ao_re = real(v(a1_out))
let ao_im = imag(v(a1_out))
let ac_re = real(v(a2_out))
let ac_im = imag(v(a2_out))
let bi_re = real(v(b_in))
let bi_im = imag(v(b_in))
let bo_re = real(v(b_out))
let bo_im = imag(v(b_out))
let co_re = real(v(c_out))
let co_im = imag(v(c_out))
wrdata cosim.dat ao_re ao_im ac_re ac_im bi_re bi_im bo_re bo_im co_re co_im
.endc
.end
"""
    _, arr = _run_ngspice_deck(deck, ["cosim.dat"])["cosim.dat"]
    freq = arr[:, 0]
    v_open = arr[:, 1] + 1j * arr[:, 2]
    v_cal = arr[:, 3] + 1j * arr[:, 4]
    v_in_b = arr[:, 5] + 1j * arr[:, 6]
    v_out_b = arr[:, 7] + 1j * arr[:, 8]
    v_true = arr[:, 9] + 1j * arr[:, 10]

    # Extract 2-port Thevenin parameters accounting for finite 1 MOhm scope load
    ratio_k = v_open / v_cal
    z_out = r_cal * r_scope * (ratio_k - 1.0) / (r_scope - ratio_k * r_cal)
    v_th = v_open * (z_out + r_scope) / r_scope

    z_in_b = r_sense * v_in_b / (1.0 - v_in_b)
    h_b = v_out_b / v_in_b

    # Naive capture & replay ignores Z_out loading -> replays V_open directly into Stage B
    v_naive = v_open * h_b
    # Impedance-corrected co-simulation
    v_cosim = v_th * (z_in_b / (z_out + z_in_b)) * h_b

    mag_true = np.abs(v_true)
    mag_naive = np.abs(v_naive)
    mag_cosim = np.abs(v_cosim)

    err_naive_pct = np.abs(mag_naive - mag_true) / np.maximum(1e-9, mag_true) * 100.0
    err_cosim_pct = np.abs(mag_cosim - mag_true) / np.maximum(1e-9, mag_true) * 100.0
    vec_err_naive_pct = np.abs(v_naive - v_true) / np.maximum(1e-9, mag_true) * 100.0
    vec_err_cosim_pct = np.abs(v_cosim - v_true) / np.maximum(1e-9, mag_true) * 100.0

    return {
        "experiment": "impedance_cosim",
        "naive_max_mag_error_pct": round(float(np.max(err_naive_pct)), 3),
        "naive_mean_mag_error_pct": round(float(np.mean(err_naive_pct)), 3),
        "naive_max_complex_error_pct": round(float(np.max(vec_err_naive_pct)), 3),
        "cosim_max_mag_error_pct": round(float(np.max(err_cosim_pct)), 4),
        "cosim_mean_mag_error_pct": round(float(np.mean(err_cosim_pct)), 4),
        "cosim_max_complex_error_pct": round(float(np.max(vec_err_cosim_pct)), 4),
        "freq_hz": [round(float(f), 1) for f in freq],
        "true_mag_db": [round(float(20.0 * math.log10(max(1e-9, m))), 3) for m in mag_true],
        "naive_mag_db": [round(float(20.0 * math.log10(max(1e-9, m))), 3) for m in mag_naive],
        "cosim_mag_db": [round(float(20.0 * math.log10(max(1e-9, m))), 3) for m in mag_cosim],
        "true_phase_deg": [round(float(np.angle(z, deg=True)), 2) for z in v_true],
        "naive_phase_deg": [round(float(np.angle(z, deg=True)), 2) for z in v_naive],
        "cosim_phase_deg": [round(float(np.angle(z, deg=True)), 2) for z in v_cosim],
    }


def _eval_power_stage_spice_batch(
    i_loads: Sequence[float],
    *,
    soa_max_a: float = 2.2,
    knee_current_a: float = 1.35,
) -> List[dict]:
    """Evaluate a batch of buck load currents in a single ngspice subprocess with hard SOA clamp."""
    validated: List[float] = []
    for raw_i in i_loads:
        val = float(raw_i)
        if not math.isfinite(val) or val < 0.0 or val > soa_max_a:
            raise ValueError(
                f"Hardware SOA guard blocked I_load={val!r}A (allowed finite [0, {soa_max_a}A])."
            )
        validated.append(val)

    if not validated:
        return []

    out_files: List[str] = []
    ctrl_cmds = ["set wr_singlescale", "set wr_vecnames"]
    for idx, il in enumerate(validated):
        fname = f"fuzz_{idx}.dat"
        out_files.append(fname)
        il_eff = max(1e-4, il)
        ctrl_cmds.extend(
            [
                f"alterparam iload = {il_eff:.6f}",
                "reset",
                "tran 20n 12u 6u",
                f"wrdata {fname} v(v_id_out) v(v_probe)",
                "destroy all",
            ]
        )

    v_knee_droop = float(knee_current_a) + 0.03
    v_knee_rip = float(knee_current_a)
    deck = f"""* Batched Buck Output Stage Sweep (Ideal vs. Nonlinear Saturation Silicon, knee={v_knee_rip:.3f}A)
.param iload = {max(1e-4, validated[0]):.6f}

* --- Ideal Linear Model ---
V_id_src v_id_raw 0 DC 5.0
R_id_dcr v_id_raw v_id_out 0.09
I_id_rip v_id_out 0 SIN(0 {{0.015 + 0.010*iload}} 500k)
I_id_dc v_id_out 0 DC {{iload}}

* --- Real Nonlinear Silicon (Core Saturation Knee @ {v_knee_rip:.3f}A + Copper DCR) ---
V_re_src v_re_raw 0 DC 5.0
R_re_dcr v_re_raw v_re_mid 0.09
B_sat v_re_mid v_re_out V = 0.035*iload + 0.52 / (1 + exp(-(iload - {v_knee_droop:.6f})/0.065))
B_rip v_re_out 0 I = (0.016 + 0.012*iload + 0.24 / (1 + exp(-(iload - {v_knee_rip:.6f})/0.055))) * sin(6.2831853 * 500e3 * time)
C_out v_re_out 0 2.2u IC=4.9
R_esr_dummy v_re_out v_probe 0.01
I_re_dc v_probe 0 DC {{iload}}

.control
{chr(10).join(ctrl_cmds)}
.endc
.end
"""
    parsed = _run_ngspice_deck(deck, out_files)
    results: List[dict] = []
    for idx, il in enumerate(validated):
        _, arr = parsed[f"fuzz_{idx}.dat"]
        v_id = arr[:, 1]
        v_re = arr[:, 2]
        v_id_mean = float(np.mean(v_id))
        v_re_mean = float(np.mean(v_re))
        rip_re_mv = float((np.max(v_re) - np.min(v_re)) * 1000.0)
        rip_id_mv = float((np.max(v_id) - np.min(v_id)) * 1000.0)
        droop_pct = (5.0 - v_re_mean) / 5.0 * 100.0
        divergence_mv = abs(v_id_mean - v_re_mean) * 1000.0 + 0.5 * abs(rip_re_mv - rip_id_mv)
        results.append(
            {
                "i_load_a": round(il, 4),
                "v_ideal_v": round(v_id_mean, 4),
                "v_real_v": round(v_re_mean, 4),
                "ripple_ideal_mvpp": round(rip_id_mv, 2),
                "ripple_real_mvpp": round(rip_re_mv, 2),
                "droop_pct": round(droop_pct, 3),
                "divergence_score": round(divergence_mv, 2),
            }
        )
    return results


def _eval_power_stage_spice(
    i_load: float,
    soa_max_a: float = 2.2,
    *,
    knee_current_a: float = 1.35,
) -> dict:
    """Evaluate one operating point in ngspice with SOA protection."""
    return _eval_power_stage_spice_batch(
        [i_load],
        soa_max_a=soa_max_a,
        knee_current_a=knee_current_a,
    )[0]


def _eval_opamp_phase_reversal_corner() -> dict:
    """Characterize op-amp overdrive / phase reversal above V_in = 2.85V via a single DC sweep."""
    deck = """* Op-Amp Unity Buffer Overdrive & Phase Reversal Corner (Single DC Sweep)
V_in in_sig 0 DC 0.5
* Ideal linear unity follower
E_id out_id 0 in_sig 0 1.0
R_id out_id 0 1k
* Real silicon JFET/BJT stage: tracks cleanly up to 2.85V, undergoes phase reversal above 2.85V
B_real out_re 0 V = (v(in_sig) <= 2.85) ? v(in_sig) : (2.85 - 3.2*(v(in_sig) - 2.85))
R_re out_re 0 1k

.control
set wr_singlescale
set wr_vecnames
dc V_in 0.5 3.4 0.05
wrdata ovd_dc.dat v(out_id) v(out_re)
.endc
.end
"""
    _, arr = _run_ngspice_deck(deck, ["ovd_dc.dat"])["ovd_dc.dat"]
    v_in = arr[:, 0]
    v_id = arr[:, 1]
    v_re = arr[:, 2]

    # Detect phase-reversal onset where slope dV_real/dV_in turns negative
    dv = np.diff(v_re) / np.maximum(1e-9, np.diff(v_in))
    neg_idx = np.where(dv < 0.0)[0]
    detected_thresh = round(float(v_in[int(neg_idx[0])]), 3) if len(neg_idx) > 0 else float(v_in[-1])

    pts = [
        {
            "v_in": round(float(x), 3),
            "v_ideal": round(float(yi), 3),
            "v_real": round(float(yr), 3),
        }
        for x, yi, yr in zip(v_in, v_id, v_re)
    ]
    return {
        "threshold_v": 2.85,
        "detected_threshold_v": detected_thresh,
        "sweep_mode": "dc",
        "points": pts,
    }


def _estimate_icrit_5pct(samples: Sequence[dict]) -> float:
    """Linearly interpolate the current where real V_out crosses 4.75V (5% droop from 5.0V)."""
    ordered = sorted(samples, key=lambda s: s["i_load_a"])
    xs = np.array([s["i_load_a"] for s in ordered], dtype=float)
    ys = np.array([s["v_real_v"] for s in ordered], dtype=float)
    target = 4.75
    for i in range(len(xs) - 1):
        if (ys[i] >= target >= ys[i + 1]) or (ys[i] <= target <= ys[i + 1]):
            dy = ys[i + 1] - ys[i]
            if abs(dy) < 1e-9:
                return float(xs[i])
            t = (target - ys[i]) / dy
            return float(xs[i] + t * (xs[i + 1] - xs[i]))
    idx = int(np.argmin(np.abs(ys - target)))
    return float(xs[idx])


def _estimate_peak_divergence_knee(samples: Sequence[dict]) -> float:
    """Locate the current of maximum model-vs-silicon divergence rate |d(divergence)/dI|."""
    ordered = sorted(samples, key=lambda s: s["i_load_a"])
    if len(ordered) < 2:
        return float(ordered[0]["i_load_a"]) if ordered else 0.0
    best_rate = -1.0
    best_x = 0.5 * (ordered[0]["i_load_a"] + ordered[-1]["i_load_a"])
    for i in range(len(ordered) - 1):
        dx = ordered[i + 1]["i_load_a"] - ordered[i]["i_load_a"]
        if dx <= 1e-9:
            continue
        rate = abs(ordered[i + 1]["divergence_score"] - ordered[i]["divergence_score"]) / dx
        if rate > best_rate:
            best_rate = rate
            best_x = 0.5 * (ordered[i]["i_load_a"] + ordered[i + 1]["i_load_a"])
    return float(best_x)


def _select_next_zoom_points(
    samples: Sequence[dict],
    count: int,
    min_spacing_a: float = 1e-4,
) -> List[float]:
    """Select next zoom currents purely from divergence gradient, curvature, and interval width.

    Contains ZERO hardcoded target voltage or current-band priors (no target leakage) and
    never falls back to a fixed midpoint when intervals shrink below 4 mA.
    """
    ordered = sorted(samples, key=lambda s: s["i_load_a"])
    n_intervals = len(ordered) - 1
    if n_intervals <= 0 or count <= 0:
        return []

    widths = [ordered[i + 1]["i_load_a"] - ordered[i]["i_load_a"] for i in range(n_intervals)]
    slopes_v = [
        (ordered[i + 1]["v_real_v"] - ordered[i]["v_real_v"]) / max(widths[i], 1e-9)
        for i in range(n_intervals)
    ]
    slopes_d = [
        (ordered[i + 1]["divergence_score"] - ordered[i]["divergence_score"]) / max(widths[i], 1e-9)
        for i in range(n_intervals)
    ]

    scored: List[Tuple[float, float, float]] = []
    for i in range(n_intervals):
        w = widths[i]
        mid = 0.5 * (ordered[i]["i_load_a"] + ordered[i + 1]["i_load_a"])
        grad_div = abs(ordered[i + 1]["divergence_score"] - ordered[i]["divergence_score"])
        grad_v_mv = abs(ordered[i + 1]["v_real_v"] - ordered[i]["v_real_v"]) * 1000.0

        curv_v_mv = 0.0
        curv_d = 0.0
        if i > 0:
            curv_v_mv = max(curv_v_mv, abs(slopes_v[i] - slopes_v[i - 1]) * w * 1000.0)
            curv_d = max(curv_d, abs(slopes_d[i] - slopes_d[i - 1]) * w)
        if i < n_intervals - 1:
            curv_v_mv = max(curv_v_mv, abs(slopes_v[i + 1] - slopes_v[i]) * w * 1000.0)
            curv_d = max(curv_d, abs(slopes_d[i + 1] - slopes_d[i]) * w)

        score = w * (2.0 + grad_div + 0.5 * grad_v_mv + 1.5 * curv_d + 1.0 * curv_v_mv)
        scored.append((score, w, mid))

    eligible = [item for item in scored if item[1] >= min_spacing_a]
    if not eligible:
        # Never loop on a hardcoded midpoint: fall back to the widest remaining intervals
        eligible = sorted(scored, key=lambda item: item[1], reverse=True)
    else:
        eligible.sort(key=lambda item: item[0], reverse=True)

    return [item[2] for item in eligible[:count]]


def run_adaptive_fuzzer(
    i_min: float = 0.1,
    i_max: float = 2.0,
    coarse_points: int = 8,
    zoom_points: int = 16,
    soa_max_a: float = 2.2,
    *,
    knee_current_a: float = 1.35,
    zoom_batch_size: int = 2,
) -> dict:
    """Run production 2-phase coarse-to-fine adaptive ngspice fuzzing (zero oracle / zero leakage).

    Executes only ``coarse_points + zoom_points`` DUT evaluations under hard SOA clamping.
    """
    if coarse_points < 2:
        raise ValueError(f"coarse_points must be >= 2 (got {coarse_points}).")
    if zoom_points < 0:
        raise ValueError(f"zoom_points must be >= 0 (got {zoom_points}).")
    if zoom_batch_size < 1:
        raise ValueError(f"zoom_batch_size must be >= 1 (got {zoom_batch_size}).")

    total_budget = coarse_points + zoom_points

    # Phase 1: Batched coarse scan (1 ngspice subprocess)
    coarse_grid = [float(x) for x in np.linspace(i_min, i_max, coarse_points)]
    adaptive_samples = _eval_power_stage_spice_batch(
        coarse_grid,
        soa_max_a=soa_max_a,
        knee_current_a=knee_current_a,
    )
    for pt in adaptive_samples:
        pt["phase"] = "coarse"

    # Phase 2: Target-agnostic curvature + divergence gradient closed-loop zoom
    zoom_done = 0
    while zoom_done < zoom_points:
        step_k = min(zoom_batch_size, zoom_points - zoom_done)
        next_xs = _select_next_zoom_points(adaptive_samples, step_k)
        if not next_xs:
            break
        batch_pts = _eval_power_stage_spice_batch(
            next_xs,
            soa_max_a=soa_max_a,
            knee_current_a=knee_current_a,
        )
        for pt in batch_pts:
            zoom_done += 1
            pt["phase"] = "zoom"
            pt["zoom_step"] = zoom_done
            adaptive_samples.append(pt)

    adaptive_icrit = _estimate_icrit_5pct(adaptive_samples)
    detected_knee = _estimate_peak_divergence_knee(adaptive_samples)
    adaptive_sorted = sorted(adaptive_samples, key=lambda s: s["i_load_a"])

    # Verify hard SOA clamp blocks both over-current and negative current
    soa_over_blocked = False
    soa_neg_blocked = False
    try:
        _eval_power_stage_spice(soa_max_a + 0.3, soa_max_a=soa_max_a, knee_current_a=knee_current_a)
    except ValueError:
        soa_over_blocked = True
    try:
        _eval_power_stage_spice(-0.1, soa_max_a=soa_max_a, knee_current_a=knee_current_a)
    except ValueError:
        soa_neg_blocked = True

    opamp_overdrive = _eval_opamp_phase_reversal_corner()

    return {
        "experiment": "adaptive_hardware_fuzzing",
        "budget": total_budget,
        "eval_count": len(adaptive_samples),
        "coarse_points": coarse_points,
        "zoom_points": zoom_points,
        "zoom_batch_size": zoom_batch_size,
        "soa_max_a": soa_max_a,
        "soa_clamp_verified": bool(soa_over_blocked and soa_neg_blocked),
        "adaptive_icrit_a": round(adaptive_icrit, 4),
        "detected_knee_a": round(detected_knee, 4),
        "adaptive_samples": adaptive_sorted,
        "opamp_phase_reversal_corner": opamp_overdrive,
    }


def benchmark_adaptive_fuzzer(
    i_min: float = 0.1,
    i_max: float = 2.0,
    coarse_points: int = 8,
    zoom_points: int = 16,
    soa_max_a: float = 2.2,
    *,
    knee_current_a: float = 1.35,
    dense_points: int = 60,
    zoom_batch_size: int = 2,
) -> dict:
    """Benchmark production ``run_adaptive_fuzzer()`` against batched dense reference & uniform baselines."""
    prod = run_adaptive_fuzzer(
        i_min=i_min,
        i_max=i_max,
        coarse_points=coarse_points,
        zoom_points=zoom_points,
        soa_max_a=soa_max_a,
        knee_current_a=knee_current_a,
        zoom_batch_size=zoom_batch_size,
    )
    total_budget = coarse_points + zoom_points

    dense_grid = [float(x) for x in np.linspace(i_min, i_max, dense_points)]
    dense_samples = _eval_power_stage_spice_batch(
        dense_grid,
        soa_max_a=soa_max_a,
        knee_current_a=knee_current_a,
    )
    true_icrit = _estimate_icrit_5pct(dense_samples)
    true_knee = _estimate_peak_divergence_knee(dense_samples)

    uniform_grid = [float(x) for x in np.linspace(i_min, i_max, total_budget)]
    uniform_samples = _eval_power_stage_spice_batch(
        uniform_grid,
        soa_max_a=soa_max_a,
        knee_current_a=knee_current_a,
    )
    uniform_icrit = _estimate_icrit_5pct(uniform_samples)

    # Dynamic knee band derived strictly from ground-truth peak divergence knee (+/- 0.225 A)
    knee_lo = true_knee - 0.225
    knee_hi = true_knee + 0.225
    zoom_pts = [s for s in prod["adaptive_samples"] if s.get("phase") == "zoom"]
    knee_band = [s for s in zoom_pts if knee_lo <= s["i_load_a"] <= knee_hi]
    knee_concentration_pct = round(100.0 * len(knee_band) / max(1, len(zoom_pts)), 1)

    adaptive_icrit = float(prod["adaptive_icrit_a"])
    return {
        **prod,
        "true_icrit_a": round(true_icrit, 4),
        "true_knee_a": round(true_knee, 4),
        "knee_band_a": [round(knee_lo, 3), round(knee_hi, 3)],
        "uniform_icrit_a": round(uniform_icrit, 4),
        "uniform_error_ma": round(abs(uniform_icrit - true_icrit) * 1000.0, 2),
        "adaptive_error_ma": round(abs(adaptive_icrit - true_icrit) * 1000.0, 2),
        "zoom_knee_concentration_pct": knee_concentration_pct,
        "dense_reference": dense_samples,
        "uniform_samples": uniform_samples,
    }
