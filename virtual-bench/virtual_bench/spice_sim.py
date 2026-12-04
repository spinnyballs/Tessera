"""Batch ngspice simulation runner for matrix switch parasitics and PSRR ripple replay."""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from typing import Dict, List, Sequence, Tuple

import numpy as np


def _ensure_ngspice() -> str:
    exe = shutil.which("ngspice")
    if not exe:
        raise RuntimeError("ngspice binary not found on PATH.")
    return exe


def _run_ngspice_deck(deck_text: str, output_files: Sequence[str]) -> Dict[str, Tuple[List[str], np.ndarray]]:
    """Execute ngspice -b in a temporary directory and parse wrdata outputs."""
    ngspice = _ensure_ngspice()
    with tempfile.TemporaryDirectory(prefix="vbench_spice_") as tmpdir:
        cir_path = os.path.join(tmpdir, "circuit.cir")
        with open(cir_path, "w", encoding="utf-8") as f:
            f.write(deck_text)

        proc = subprocess.run(
            [ngspice, "-b", cir_path],
            cwd=tmpdir,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"ngspice exited with {proc.returncode}.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )

        parsed: Dict[str, Tuple[List[str], np.ndarray]] = {}
        for fname in output_files:
            fpath = os.path.join(tmpdir, fname)
            if not os.path.exists(fpath):
                raise RuntimeError(f"Expected ngspice output '{fname}' was not created.\nSTDOUT:\n{proc.stdout}")
            with open(fpath, "r", encoding="utf-8") as f:
                lines = [ln.strip() for ln in f if ln.strip()]
            if len(lines) < 2:
                raise RuntimeError(f"ngspice output '{fname}' has insufficient lines ({len(lines)}).")
            headers = lines[0].split()
            rows = []
            for ln in lines[1:]:
                vals = [float(tok) for tok in ln.split()]
                assert len(vals) == len(headers), f"Column mismatch in {fname}: {len(vals)} vs {len(headers)}"
                rows.append(vals)
            arr = np.asarray(rows, dtype=float)
            assert not np.isnan(arr).any(), f"NaN encountered in ngspice output {fname}"
            parsed[fname] = (headers, arr)
        return parsed


def _measure_step_overshoot(time_s: np.ndarray, v_out: np.ndarray, target_final: float) -> Tuple[float, float]:
    """Compute percent overshoot relative to steady-state final value and settling time."""
    v_steady = float(np.mean(v_out[-max(10, len(v_out) // 10) :]))
    ref = v_steady if abs(v_steady) > 1e-6 else target_final
    v_peak = float(np.max(v_out))
    overshoot_pct = max(0.0, (v_peak - ref) / abs(ref) * 100.0)
    # 2% settling time
    tol = 0.02 * abs(ref)
    outside = np.where(np.abs(v_out - ref) > tol)[0]
    settle_ns = float(time_s[outside[-1]] * 1e9) if len(outside) > 0 and outside[-1] < len(time_s) - 1 else float(time_s[-1] * 1e9)
    return round(overshoot_pct, 2), round(settle_ns, 1)


def sim_opamp_matrix_parasitics(
    rf_ohms_list: Sequence[float] = (2000.0, 10000.0, 47000.0, 100000.0),
) -> dict:
    """Compare Ideal Custom PCB vs. CH446Q Matrix-Routed 10x Op-Amp across feedback resistors."""
    cases = []
    for rf in rf_ohms_list:
        rg = rf / 9.0  # Non-inverting gain = 1 + Rf/Rg = 10 (20 dB)

        def build_deck(matrix_mode: bool) -> str:
            if matrix_mode:
                # Tile A0 (opamp) + Tile A1 (external Rf/Rg) + Scope CH1 tap on OUT
                # IN- node has 3 pogo+CH446Q switch ports (~70.5pF total) and 130 Ohm switch series paths
                r_sw_path = 130.06  # 2 * (65 + 0.03) Ohm
                c_sum_node = 70.5e-12
                c_out_node = 62.0e-12  # A0.OUT + A1.Rf + Scope tap (15pF + 23.5pF + 23.5pF)
                c_in_pos = 23.5e-12
            else:
                r_sw_path = 0.05
                c_sum_node = 1.0e-12
                c_out_node = 16.0e-12  # 1pF PCB + 15pF scope probe
                c_in_pos = 1.0e-12

            return f"""* 10x Non-Inverting Op-Amp (GBW = 10 MHz) - {'Matrix' if matrix_mode else 'Ideal'}
V_in in_src 0 DC 0 AC 1 PULSE(0 0.1 20n 5n 5n 4u 8u)
R_src in_src in_pos_pad 50
C_inp in_pos_pad 0 {c_in_pos}

* Behavioral 10MHz GBW Op-Amp Macromodel (A0=1e5, fp1=100Hz, fp2=25MHz, Rout=40 Ohm)
E_gain g1 0 in_pos_pad in_neg_pad 1e5
R_p1 g1 g1_f 1k
C_p1 g1_f 0 1.59155u
E_buf1 g2 0 g1_f 0 1.0
R_p2 g2 g2_f 1k
C_p2 g2_f 0 6.366p
E_out op_raw 0 g2_f 0 1.0
R_op_out op_raw out_pad 40

* Output parasitic capacitance + Scope 1MOhm tap
C_out out_pad 0 {c_out_node}
R_scope out_pad 0 1Meg

* Feedback divider routed across {'CH446Q matrix' if matrix_mode else 'PCB traces'}
R_sw_fb out_pad fb_tap {r_sw_path}
R_f fb_tap sum_mid {rf}
R_sw_sum sum_mid in_neg_pad {r_sw_path}
R_g in_neg_pad gnd_sw {rg}
R_sw_gnd gnd_sw 0 {r_sw_path}
C_sum in_neg_pad 0 {c_sum_node}

.control
set wr_singlescale
set wr_vecnames
ac dec 40 1k 20Meg
let gain_db = vdb(out_pad)
let phase_deg = cph(v(out_pad))*180/pi
wrdata ac_out.dat gain_db phase_deg

tran 2n 2.5u
wrdata tran_out.dat v(out_pad) v(in_src)
.endc
.end
"""

        ideal_res = _run_ngspice_deck(build_deck(False), ["ac_out.dat", "tran_out.dat"])
        matrix_res = _run_ngspice_deck(build_deck(True), ["ac_out.dat", "tran_out.dat"])

        def extract_metrics(res: Dict[str, Tuple[List[str], np.ndarray]]) -> dict:
            _, ac = res["ac_out.dat"]
            freq = ac[:, 0]
            gain_db = ac[:, 1]
            phase_deg = ac[:, 2]
            dc_gain = float(gain_db[0])
            peak_gain = float(np.max(gain_db))
            peaking_db = round(max(0.0, peak_gain - dc_gain), 2)
            # -3dB bandwidth
            below = np.where(gain_db <= dc_gain - 3.0)[0]
            bw_mhz = round(float(freq[below[0]] / 1e6), 3) if len(below) > 0 else round(float(freq[-1] / 1e6), 3)

            _, tr = res["tran_out.dat"]
            t_s = tr[:, 0]
            v_out = tr[:, 1]
            overshoot_pct, settle_ns = _measure_step_overshoot(t_s, v_out, 1.0)

            # Downsample arrays for compact JSON/charting
            ac_idx = np.linspace(0, len(freq) - 1, 90, dtype=int)
            tr_idx = np.linspace(0, len(t_s) - 1, 140, dtype=int)
            return {
                "dc_gain_db": round(dc_gain, 2),
                "peaking_db": peaking_db,
                "bw_3db_mhz": bw_mhz,
                "overshoot_pct": overshoot_pct,
                "settle_ns": settle_ns,
                "freq_hz": [round(float(x), 1) for x in freq[ac_idx]],
                "gain_db": [round(float(x), 3) for x in gain_db[ac_idx]],
                "phase_deg": [round(float(x), 2) for x in phase_deg[ac_idx]],
                "time_ns": [round(float(x * 1e9), 2) for x in t_s[tr_idx]],
                "v_step": [round(float(x), 4) for x in v_out[tr_idx]],
            }

        m_ideal = extract_metrics(ideal_res)
        m_matrix = extract_metrics(matrix_res)

        cases.append(
            {
                "rf_ohm": int(rf),
                "rg_ohm": round(rg, 1),
                "ideal": m_ideal,
                "matrix": m_matrix,
                "safe_for_matrix": bool(m_matrix["peaking_db"] <= 2.5 and m_matrix["overshoot_pct"] <= 25.0),
            }
        )

    return {
        "experiment": "opamp_matrix_parasitics",
        "topology": "10x Non-Inverting Op-Amp (GBW=10MHz)",
        "cases": cases,
        "engineering_rule": "Keep external matrix-routed Rf <= 10 kOhm (or keep Rf/Rg local on the tile) to avoid CH446Q summing-node peaking.",
    }


def sim_i2c_switch_comparison(pullup_ohms: float = 2200.0, bus_freq_hz: float = 400e3) -> dict:
    """Compare I2C SDA/SCL rise time and V_OL step across CH446Q vs. SN74CB3Q FET bus switches."""
    scenarios = [
        {"mode": "400kHz Fast-Mode", "freq_hz": bus_freq_hz, "pullup_ohm": pullup_ohms, "tr_limit_ns": 300.0},
        {"mode": "1MHz Fast-Mode Plus", "freq_hz": 1e6, "pullup_ohm": 680.0, "tr_limit_ns": 120.0},
    ]

    results = []
    for sc in scenarios:
        period_s = 1.0 / sc["freq_hz"]
        half_s = period_s / 2.0
        tstop_s = period_s * 2.2
        tstep_s = period_s / 400.0

        def build_i2c_deck(switch_kind: str) -> str:
            if switch_kind == "CH446Q":
                r_sw = 130.06     # 2 x CH446Q pass (65 Ohm each) between MCU bay & sensor bay
                c_bus = 71.0e-12  # 3 x CH446Q (66pF) + 5pF trace
                c_mcu = 5.0e-12
                c_sen = 10.0e-12  # 2 sensors x 5pF pin cap
            else:  # SN74CB3Q
                r_sw = 10.06      # 2 x CB3Q (5 Ohm each)
                c_bus = 20.0e-12  # 3 x CB3Q (15pF) + 5pF trace (LA monitored inside FPGA)
                c_mcu = 5.0e-12
                c_sen = 10.0e-12

            # Open-drain pulldown controlled by V_ctrl (1 = pull low, 0 = release to pullup)
            return f"""* I2C Open-Drain Bus Switch Comparison ({switch_kind}, {sc['mode']})
V_dd vdd 0 DC 3.3
V_ctrl ctrl 0 PULSE(3.3 0 {0.35*period_s} 2n 2n {half_s} {period_s})

* MCU open-drain MOSFET (R_on ~ 25 Ohm when ctrl > 1.65V, else 10Meg)
B_drv mcu_pin 0 I = (v(ctrl) > 1.65) ? (v(mcu_pin)/25.0) : (v(mcu_pin)/10Meg)
C_mcu mcu_pin 0 {c_mcu}

* Series switch resistance across bay routing + bus capacitance + sensor load
R_sw mcu_pin sda_bus {r_sw}
C_bus sda_bus 0 {c_bus}
R_pu vdd sda_bus {sc['pullup_ohm']}
C_sen sda_bus 0 {c_sen}

.control
set wr_singlescale
set wr_vecnames
tran {tstep_s} {tstop_s}
wrdata i2c_out.dat v(sda_bus) v(mcu_pin) v(ctrl)
.endc
.end
"""

        case_entry = {
            "mode": sc["mode"],
            "freq_hz": sc["freq_hz"],
            "pullup_ohm": sc["pullup_ohm"],
            "tr_limit_ns": sc["tr_limit_ns"],
            "vol_limit_v": 0.4,
        }

        for kind in ("CH446Q", "CB3Q"):
            out = _run_ngspice_deck(build_i2c_deck(kind), ["i2c_out.dat"])
            _, arr = out["i2c_out.dat"]
            t_s = arr[:, 0]
            v_bus = arr[:, 1]
            v_ctrl = arr[:, 3]

            # V_OL during active pulldown (when ctrl > 2.5V and bus settled low)
            low_mask = (v_ctrl > 2.5) & (t_s > 0.1 * period_s) & (t_s < 0.34 * period_s)
            v_ol = float(np.min(v_bus[low_mask])) if np.any(low_mask) else float(np.min(v_bus))

            # Rising edge from 10% (0.33V) to 90% (2.97V) during first release after 0.35*period_s
            rel_mask = (t_s >= 0.34 * period_s) & (t_s <= 0.85 * period_s)
            t_rel = t_s[rel_mask]
            v_rel = v_bus[rel_mask]
            idx10 = np.where(v_rel >= 0.33)[0]
            idx90 = np.where(v_rel >= 2.97)[0]
            if len(idx10) > 0 and len(idx90) > 0:
                tr_ns = float((t_rel[idx90[0]] - t_rel[idx10[0]]) * 1e9)
            else:
                tr_ns = float((t_rel[-1] - t_rel[0]) * 1e9)

            t_uniform = np.linspace(0.0, float(t_s[-1]), 160)
            v_uniform = np.interp(t_uniform, t_s, v_bus)
            case_entry[kind] = {
                "v_ol_v": round(v_ol, 3),
                "t_rise_10_90_ns": round(tr_ns, 1),
                "passes_timing": bool(tr_ns <= sc["tr_limit_ns"]),
                "passes_vol": bool(v_ol <= 0.4),
                "passes_i2c_spec": bool(tr_ns <= sc["tr_limit_ns"] and v_ol <= 0.4),
                "time_ns": [round(float(x * 1e9), 2) for x in t_uniform],
                "v_sda": [round(float(x), 4) for x in v_uniform],
            }

        results.append(case_entry)

    return {
        "experiment": "i2c_switch_comparison",
        "scenarios": results,
    }


def sim_psrr_ripple_replay() -> dict:
    """Stage 1 buck switching ripple capture -> Stage 2 AWG/Bias-T PSRR feedthrough & RC filter fix."""
    # Stage 1: 500 kHz buck output stage driving 500mA load with realistic output cap ESR + switching ringing
    deck_stage1 = """* Stage 1: 5V Buck Switching Output Stage (500 kHz, 500mA Load)
V_in vin 0 DC 12.0
* PWM switch node (500 kHz, D ~ 0.417, 5ns edges)
V_sw sw 0 PULSE(0 12.0 0 5n 5n 830n 2u)
L_buck sw vout_l 4.7u IC=0.50
R_l_dcr vout_l vout 0.08
* Output capacitor with 65mOhm ESR + 2.5nH ESL producing ~150-230mVpp ripple + switching spikes
C_out vout cap_mid 10u IC=5.0
R_esr cap_mid cap_esl 0.065
L_esl cap_esl 0 2.5n
I_load vout 0 DC 0.50

.control
set wr_singlescale
set wr_vecnames
tran 5n 30u 22u uic
wrdata stage1.dat v(vout)
.endc
.end
"""
    s1 = _run_ngspice_deck(deck_stage1, ["stage1.dat"])
    _, arr1 = s1["stage1.dat"]
    t_s1 = arr1[:, 0] - arr1[0, 0]
    v_s1 = arr1[:, 1]

    # Normalize & center ripple around exact 5.000V nominal so we inspect pure AC ripple & injection
    v_dc_s1 = float(np.mean(v_s1))
    v_ripple = v_s1 - v_dc_s1
    # Downsample to 250 points for clean PWL replay into Stage 2
    pwl_idx = np.linspace(0, len(t_s1) - 1, 250, dtype=int)
    t_pwl = t_s1[pwl_idx]
    v_pwl = 5.0 + v_ripple[pwl_idx]
    pwl_pairs = " ".join(f"{t:.9e} {v:.6f}" for t, v in zip(t_pwl, v_pwl))

    def build_stage2_deck(supply_mode: str) -> str:
        if supply_mode == "naive_dc":
            src = "V_sup vdd_src 0 DC 5.0"
            filt = "R_feed vdd_src vdd_amp 0.05"
        elif supply_mode == "ripple_raw":
            src = f"V_sup vdd_src 0 PWL({pwl_pairs})"
            filt = "R_feed vdd_src vdd_amp 0.05"
        else:  # filtered with RC rail filter tile (10 Ohm + 10 uF)
            src = f"V_sup vdd_src 0 PWL({pwl_pairs})"
            filt = "R_feed vdd_src vdd_amp 10.0\nC_filt vdd_amp 0 10u IC=5.0"

        return f"""* Stage 2: Analog Sensor Pre-Amp with High-Frequency PSRR Roll-off ({supply_mode})
{src}
{filt}
C_decouple vdd_amp 0 100n IC=5.0

* Sensor DC signal (1.250V) + gain-2.0 pre-amp
V_sig sig_in 0 DC 1.25

* AC deviation around 5.0V rail so t=0 does not inject a 5V step
B_ac vdd_ac 0 V = v(vdd_amp) - 5.0
* Behavioral supply feedthrough path modeling finite high-frequency PSRR:
* DC PSRR ~ -80dB (1e-4), rolling up at 20dB/dec above 20kHz
C_psrr vdd_ac psrr_hp 1n
R_psrr psrr_hp 0 4.7k
B_out amp_out 0 V = 2.0*v(sig_in) + 1e-4*v(vdd_ac) + 0.15*v(psrr_hp)
R_load amp_out 0 10k

.control
set wr_singlescale
set wr_vecnames
tran 10n {t_pwl[-1]:.9e} {0.25*t_pwl[-1]:.9e} uic
wrdata stage2.dat v(vdd_amp) v(amp_out)
.endc
.end
"""

    s2_naive = _run_ngspice_deck(build_stage2_deck("naive_dc"), ["stage2.dat"])["stage2.dat"][1]
    s2_raw = _run_ngspice_deck(build_stage2_deck("ripple_raw"), ["stage2.dat"])["stage2.dat"][1]
    s2_filt = _run_ngspice_deck(build_stage2_deck("ripple_filtered"), ["stage2.dat"])["stage2.dat"][1]

    def pp_mv(vec: np.ndarray) -> float:
        return round(float((np.max(vec) - np.min(vec)) * 1000.0), 3)

    t_start = max(float(s2_naive[0, 0]), float(s2_raw[0, 0]), float(s2_filt[0, 0]))
    t_end = min(float(s2_naive[-1, 0]), float(s2_raw[-1, 0]), float(s2_filt[-1, 0]))
    t_common = np.linspace(t_start, t_end, 160)
    t_plot_us = [round(float((t - t_start) * 1e6), 3) for t in t_common]

    return {
        "experiment": "psrr_ripple_replay",
        "stage1_vdc_v": round(v_dc_s1, 3),
        "stage1_ripple_vpp_mv": pp_mv(v_s1),
        "naive_dc_output_noise_mvpp": pp_mv(s2_naive[:, 2]),
        "injected_raw_output_noise_mvpp": pp_mv(s2_raw[:, 2]),
        "filtered_output_noise_mvpp": pp_mv(s2_filt[:, 2]),
        "attenuation_db": round(
            20.0 * math.log10(max(1e-6, pp_mv(s2_raw[:, 2])) / max(1e-6, pp_mv(s2_filt[:, 2]))), 1
        ),
        "waveforms": {
            "time_us": t_plot_us,
            "stage1_rail_v": [round(float(x), 4) for x in np.interp(t_common, s2_raw[:, 0], s2_raw[:, 1])],
            "filtered_rail_v": [round(float(x), 4) for x in np.interp(t_common, s2_filt[:, 0], s2_filt[:, 1])],
            "naive_amp_out_v": [round(float(x), 5) for x in np.interp(t_common, s2_naive[:, 0], s2_naive[:, 2])],
            "raw_amp_out_v": [round(float(x), 5) for x in np.interp(t_common, s2_raw[:, 0], s2_raw[:, 2])],
            "filtered_amp_out_v": [round(float(x), 5) for x in np.interp(t_common, s2_filt[:, 0], s2_filt[:, 2])],
        },
    }
