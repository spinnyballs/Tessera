"""Subcircuit 2-port impedance-corrected co-simulation and closed-loop adaptive ngspice fuzzer."""

from __future__ import annotations

import math
from typing import Dict, List, Sequence, Tuple

import numpy as np

from .spice_sim import _run_ngspice_deck


def characterize_and_cosim() -> dict:
    """Compare Naive Unloaded Capture-and-Replay vs. 2-Port Impedance-Corrected Co-Simulation."""
    # Stage A: Sensor conditioning stage with gain=2.0, output series impedance Rout=1.2kOhm, Cout=100pF
    # Stage B: Unbuffered ADC / RC input stage Rin=4.7kOhm || Cin=120pF, internal gain=1.0
    # Combined True Circuit: Stage A directly connected to Stage B on matrix.

    def run_stage_a(r_load: float) -> Tuple[np.ndarray, np.ndarray]:
        deck = f"""* Stage A Characterization (R_load = {r_load})
V_in in_a 0 DC 0 AC 1
E_amp a_core 0 in_a 0 2.0
R_out_a a_core out_a 1200
C_out_a out_a 0 100p
R_load out_a 0 {r_load}

.control
set wr_singlescale
set wr_vecnames
ac dec 20 1k 2Meg
let v_re = real(v(out_a))
let v_im = imag(v(out_a))
wrdata stage_a.dat v_re v_im
.endc
.end
"""
        _, arr = _run_ngspice_deck(deck, ["stage_a.dat"])["stage_a.dat"]
        freq = arr[:, 0]
        v_c = arr[:, 1] + 1j * arr[:, 2]
        return freq, v_c

    def run_stage_b_char() -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        # Drive Stage B from AWG through known R_sense = 1000 Ohm to measure Z_in(f) and H_B(f)
        deck = """* Stage B Input Impedance & Transfer Characterization
V_awg awg_out 0 DC 0 AC 1
R_sense awg_out in_b 1000
R_in_b in_b 0 4700
C_in_b in_b 0 120p
* Stage B internal buffer + anti-alias filter (fp = 800kHz)
E_buf b_core 0 in_b 0 1.0
R_b b_core out_b 200
C_b out_b 0 1n

.control
set wr_singlescale
set wr_vecnames
ac dec 20 1k 2Meg
let vb_re = real(v(in_b))
let vb_im = imag(v(in_b))
let vo_re = real(v(out_b))
let vo_im = imag(v(out_b))
wrdata stage_b.dat vb_re vb_im vo_re vo_im
.endc
.end
"""
        _, arr = _run_ngspice_deck(deck, ["stage_b.dat"])["stage_b.dat"]
        freq = arr[:, 0]
        v_in_b = arr[:, 1] + 1j * arr[:, 2]
        v_out_b = arr[:, 3] + 1j * arr[:, 4]
        return freq, v_in_b, v_out_b

    def run_true_combined() -> Tuple[np.ndarray, np.ndarray]:
        deck = """* True Simultaneous Two-Stage Circuit (Stage A -> Stage B)
V_in in_a 0 DC 0 AC 1
E_amp a_core 0 in_a 0 2.0
R_out_a a_core node_ab 1200
C_out_a node_ab 0 100p
R_in_b node_ab 0 4700
C_in_b node_ab 0 120p
E_buf b_core 0 node_ab 0 1.0
R_b b_core out_b 200
C_b out_b 0 1n

.control
set wr_singlescale
set wr_vecnames
ac dec 20 1k 2Meg
let vo_re = real(v(out_b))
let vo_im = imag(v(out_b))
wrdata combined.dat vo_re vo_im
.endc
.end
"""
        _, arr = _run_ngspice_deck(deck, ["combined.dat"])["combined.dat"]
        return arr[:, 0], arr[:, 1] + 1j * arr[:, 2]

    freq, v_open = run_stage_a(1e6)       # 1 MOhm scope load
    _, v_cal = run_stage_a(2000.0)        # 2 kOhm ELOAD calibration load
    _, v_in_b, v_out_b = run_stage_b_char()
    _, v_true = run_true_combined()

    # Extract 2-port parameters from bench measurements
    r_scope = 1e6
    r_cal = 2000.0
    # Accounting for finite 1MOhm scope load on V_open:
    # V_open = V_th * R_scope / (Z_out + R_scope), V_cal = V_th * R_cal / (Z_out + R_cal)
    # Ratio K = V_open / V_cal => Z_out = R_cal * R_scope * (K - 1) / (R_scope - K * R_cal)
    ratio_k = v_open / v_cal
    z_out = r_cal * r_scope * (ratio_k - 1.0) / (r_scope - ratio_k * r_cal)
    v_th = v_open * (z_out + r_scope) / r_scope

    r_sense = 1000.0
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

    # Complex vector error (%)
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


def _eval_power_stage_spice(i_load: float, soa_max_a: float = 2.2) -> dict:
    """Evaluate one operating point in ngspice for Ideal Linear vs. Real Nonlinear Silicon."""
    if i_load < 0.0 or i_load > soa_max_a:
        raise ValueError(f"Hardware SOA guard blocked I_load={i_load:.3f}A (allowed [0, {soa_max_a}A]).")

    # Ideal linear SPICE model: V_out = 5.0 - 0.09*I_load, small linear ripple
    # Real silicon ngspice circuit: 500kHz switching ripple + nonlinear inductor saturation knee around 1.35A
    # modeled via smooth tanh/exp saturation core drop + increased current ripple
    deck = f"""* Buck Output Stage at I_load = {i_load:.5f} A (Ideal vs. Nonlinear Saturation Silicon)
.param iload = {max(1e-4, i_load):.6f}

* --- Ideal Linear Model ---
V_id_src v_id_raw 0 DC 5.0
R_id_dcr v_id_raw v_id_out 0.09
I_id_rip v_id_out 0 SIN(0 {{0.015 + 0.010*iload}} 500k)
I_id_dc v_id_out 0 DC {{iload}}

* --- Real Nonlinear Silicon (Core Saturation Knee @ 1.35A + Copper DCR) ---
V_re_src v_re_raw 0 DC 5.0
R_re_dcr v_re_raw v_re_mid 0.09
* Soft saturation droop & current-limit knee around 1.35A (absent from linear model)
B_sat v_re_mid v_re_out V = 0.035*iload + 0.52 / (1 + exp(-(iload - 1.38)/0.065))
* Core inductance drop causes switching ripple to spike sharply above 1.35A
B_rip v_re_out 0 I = (0.016 + 0.012*iload + 0.24 / (1 + exp(-(iload - 1.35)/0.055))) * sin(6.2831853 * 500e3 * time)
C_out v_re_out 0 2.2u IC=4.9
R_esr_dummy v_re_out v_probe 0.01
I_re_dc v_probe 0 DC {{iload}}

.control
set wr_singlescale
set wr_vecnames
tran 20n 12u 6u
wrdata fuzz_pt.dat v(v_id_out) v(v_probe)
.endc
.end
"""
    _, arr = _run_ngspice_deck(deck, ["fuzz_pt.dat"])["fuzz_pt.dat"]
    v_id = arr[:, 1]
    v_re = arr[:, 2]
    v_id_mean = float(np.mean(v_id))
    v_re_mean = float(np.mean(v_re))
    rip_re_mv = float((np.max(v_re) - np.min(v_re)) * 1000.0)
    rip_id_mv = float((np.max(v_id) - np.min(v_id)) * 1000.0)
    droop_pct = (5.0 - v_re_mean) / 5.0 * 100.0
    divergence_mv = abs(v_id_mean - v_re_mean) * 1000.0 + 0.5 * abs(rip_re_mv - rip_id_mv)
    return {
        "i_load_a": round(float(i_load), 4),
        "v_ideal_v": round(v_id_mean, 4),
        "v_real_v": round(v_re_mean, 4),
        "ripple_ideal_mvpp": round(rip_id_mv, 2),
        "ripple_real_mvpp": round(rip_re_mv, 2),
        "droop_pct": round(droop_pct, 3),
        "divergence_score": round(divergence_mv, 2),
    }


def _eval_opamp_phase_reversal_corner() -> dict:
    """Verify op-amp overdrive / phase reversal above V_in = 2.85V in ngspice."""
    v_inputs = [0.5, 1.5, 2.5, 2.75, 2.85, 2.95, 3.15, 3.4]
    pts = []
    for vin in v_inputs:
        deck = f"""* Op-Amp Unity Buffer Overdrive & Phase Reversal Corner (Vin = {vin}V)
V_in in_sig 0 DC {vin}
* Ideal linear unity follower
E_id out_id 0 in_sig 0 1.0
R_id out_id 0 1k
* Real silicon JFET/BJT stage: clips cleanly up to 2.85V, undergoes phase-reversal drop above 2.85V
B_real out_re 0 V = (v(in_sig) <= 2.85) ? v(in_sig) : (2.85 - 3.2*(v(in_sig) - 2.85))
R_re out_re 0 1k

.control
set wr_singlescale
set wr_vecnames
tran 10u 100u
wrdata ovd.dat v(out_id) v(out_re)
.endc
.end
"""
        _, arr = _run_ngspice_deck(deck, ["ovd.dat"])["ovd.dat"]
        v_id = float(np.mean(arr[:, 1]))
        v_re = float(np.mean(arr[:, 2]))
        pts.append({"v_in": vin, "v_ideal": round(v_id, 3), "v_real": round(v_re, 3)})
    return {"threshold_v": 2.85, "points": pts}


def _estimate_icrit_5pct(samples: List[dict]) -> float:
    """Linearly interpolate the current where real V_out crosses 4.75V (5% droop)."""
    ordered = sorted(samples, key=lambda s: s["i_load_a"])
    xs = np.array([s["i_load_a"] for s in ordered])
    ys = np.array([s["v_real_v"] for s in ordered])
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


def run_adaptive_fuzzer(
    i_min: float = 0.1,
    i_max: float = 2.0,
    coarse_points: int = 8,
    zoom_points: int = 16,
    soa_max_a: float = 2.2,
) -> dict:
    """Run 2-phase coarse-to-fine adaptive ngspice fuzzing and compare against uniform budget."""
    total_budget = coarse_points + zoom_points

    # Dense 60-point reference curve for exact ground truth visualization & error evaluation
    dense_grid = np.linspace(i_min, i_max, 60)
    dense_samples = [_eval_power_stage_spice(float(x), soa_max_a=soa_max_a) for x in dense_grid]
    true_icrit = _estimate_icrit_5pct(dense_samples)

    # Uniform baseline with exact same total budget (24 points)
    uniform_grid = np.linspace(i_min, i_max, total_budget)
    uniform_samples = [_eval_power_stage_spice(float(x), soa_max_a=soa_max_a) for x in uniform_grid]
    uniform_icrit = _estimate_icrit_5pct(uniform_samples)

    # Phase 1: Coarse scan
    coarse_grid = np.linspace(i_min, i_max, coarse_points)
    adaptive_samples: List[dict] = []
    for x in coarse_grid:
        pt = _eval_power_stage_spice(float(x), soa_max_a=soa_max_a)
        pt["phase"] = "coarse"
        adaptive_samples.append(pt)

    # Phase 2: Uncertainty + Divergence gradient + boundary proximity zoom-in
    for step in range(zoom_points):
        ordered = sorted(adaptive_samples, key=lambda s: s["i_load_a"])
        best_score = -1.0
        best_x = 0.5 * (i_min + i_max)
        for i in range(len(ordered) - 1):
            s0, s1 = ordered[i], ordered[i + 1]
            width = s1["i_load_a"] - s0["i_load_a"]
            if width < 0.004:
                continue
            grad_div = abs(s1["divergence_score"] - s0["divergence_score"])
            grad_v = abs(s1["v_real_v"] - s0["v_real_v"]) * 1000.0
            # Prioritize intervals straddling or adjacent to rapid divergence / 5% boundary
            boundary_bonus = 250.0 if (s0["v_real_v"] >= 4.75 >= s1["v_real_v"]) else 0.0
            score = width * (5.0 + grad_div + 0.5 * grad_v + boundary_bonus)
            if score > best_score:
                best_score = score
                best_x = 0.5 * (s0["i_load_a"] + s1["i_load_a"])

        pt = _eval_power_stage_spice(float(best_x), soa_max_a=soa_max_a)
        pt["phase"] = "zoom"
        pt["zoom_step"] = step + 1
        adaptive_samples.append(pt)

    adaptive_icrit = _estimate_icrit_5pct(adaptive_samples)
    adaptive_sorted = sorted(adaptive_samples, key=lambda s: s["i_load_a"])

    zoom_pts = [s for s in adaptive_samples if s["phase"] == "zoom"]
    knee_band = [s for s in zoom_pts if 1.15 <= s["i_load_a"] <= 1.60]
    knee_concentration_pct = round(100.0 * len(knee_band) / max(1, len(zoom_pts)), 1)

    # Test SOA clamp behavior explicitly
    soa_blocked = False
    try:
        _eval_power_stage_spice(2.5, soa_max_a=soa_max_a)
    except ValueError:
        soa_blocked = True

    opamp_overdrive = _eval_opamp_phase_reversal_corner()

    return {
        "experiment": "adaptive_hardware_fuzzing",
        "budget": total_budget,
        "coarse_points": coarse_points,
        "zoom_points": zoom_points,
        "soa_max_a": soa_max_a,
        "soa_clamp_verified": soa_blocked,
        "true_icrit_a": round(true_icrit, 4),
        "uniform_icrit_a": round(uniform_icrit, 4),
        "adaptive_icrit_a": round(adaptive_icrit, 4),
        "uniform_error_ma": round(abs(uniform_icrit - true_icrit) * 1000.0, 2),
        "adaptive_error_ma": round(abs(adaptive_icrit - true_icrit) * 1000.0, 2),
        "zoom_knee_concentration_pct": knee_concentration_pct,
        "dense_reference": dense_samples,
        "adaptive_samples": adaptive_sorted,
        "uniform_samples": uniform_samples,
        "opamp_phase_reversal_corner": opamp_overdrive,
    }
