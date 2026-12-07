"""Hardened batch ngspice simulation runner for matrix switch parasitics and PSRR ripple replay.

All Op-Amp and I2C matrix parasitics are sourced directly from ``BoardSpec``, ``AutoRouter``,
and P0.5's ``export_route_subckt()`` so simulation decks stay 1-to-1 aligned with the frozen
Rev-1 electrical specification.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .router import AutoRouter, LogicalNet
from .spec import BoardSpec, SWITCH_MODELS, TILE_LIBRARY, build_default_board_spec
from .spice_backannotate import export_route_subckt


def _ensure_ngspice() -> str:
    """Resolve the ngspice executable cleanly across Linux, macOS, and Windows.

    Resolution order:
    1. ``NGSPICE_BIN`` environment variable (explicit file path or command on PATH).
    2. ``ngspice_con`` (Windows headless console binary) then ``ngspice`` on PATH.
    """
    env_bin = os.environ.get("NGSPICE_BIN")
    if env_bin:
        resolved = env_bin if os.path.isfile(env_bin) else shutil.which(env_bin)
        if not resolved:
            raise RuntimeError(f"NGSPICE_BIN='{env_bin}' does not point to an executable ngspice binary.")
        return resolved

    candidates = ("ngspice_con", "ngspice") if os.name == "nt" else ("ngspice",)
    for name in candidates:
        exe = shutil.which(name)
        if exe:
            return exe
    raise RuntimeError("ngspice binary not found on PATH (checked NGSPICE_BIN, ngspice_con, ngspice).")


def _run_ngspice_deck(
    deck_text: str,
    output_files: Sequence[str],
    *,
    extra_files: Optional[Dict[str, str]] = None,
    timeout: int = 45,
) -> Dict[str, Tuple[List[str], np.ndarray]]:
    """Execute ``ngspice -b`` in a temporary directory and parse ``wrdata`` outputs."""
    ngspice = _ensure_ngspice()
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    with tempfile.TemporaryDirectory(prefix="vbench_spice_") as tmpdir:
        if extra_files:
            for rel_name, content in extra_files.items():
                with open(os.path.join(tmpdir, rel_name), "w", encoding="utf-8") as ef:
                    ef.write(content)

        cir_path = os.path.join(tmpdir, "circuit.cir")
        with open(cir_path, "w", encoding="utf-8") as f:
            f.write(deck_text)

        proc = subprocess.run(
            [ngspice, "-b", cir_path],
            cwd=tmpdir,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"ngspice exited with {proc.returncode}.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )

        parsed: Dict[str, Tuple[List[str], np.ndarray]] = {}
        for fname in output_files:
            fpath = os.path.join(tmpdir, fname)
            if not os.path.exists(fpath):
                raise RuntimeError(
                    f"Expected ngspice output '{fname}' was not created.\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
                )
            with open(fpath, "r", encoding="utf-8") as f:
                lines = [ln.strip() for ln in f if ln.strip()]
            if len(lines) < 2:
                raise RuntimeError(f"ngspice output '{fname}' has insufficient lines ({len(lines)}).")
            headers = lines[0].split()
            n_cols = len(headers)
            rows: List[List[float]] = []
            for row_idx, ln in enumerate(lines[1:], start=2):
                toks = ln.split()
                if len(toks) != n_cols:
                    raise RuntimeError(
                        f"Column mismatch in '{fname}' line {row_idx}: expected {n_cols} columns, got {len(toks)}."
                    )
                try:
                    vals = [float(tok) for tok in toks]
                except ValueError as exc:
                    raise RuntimeError(
                        f"Non-numeric token in '{fname}' line {row_idx}: {ln!r}"
                    ) from exc
                rows.append(vals)
            arr = np.asarray(rows, dtype=float)
            if not np.all(np.isfinite(arr)):
                raise RuntimeError(f"Non-finite value (NaN/Inf) encountered in ngspice output '{fname}'.")
            parsed[fname] = (headers, arr)
        return parsed


def _measure_step_overshoot(
    time_s: np.ndarray,
    v_out: np.ndarray,
    target_final: float,
    t_delay_s: float = 20e-9,
) -> Tuple[float, float, bool]:
    """Compute step overshoot (%), 2% settling time (ns) after ``t_delay_s``, and settled flag."""
    post_mask = time_s >= t_delay_s
    if np.count_nonzero(post_mask) < 10:
        t_rel = time_s - float(time_s[0])
        v_post = v_out
    else:
        t_rel = time_s[post_mask] - t_delay_s
        v_post = v_out[post_mask]

    tail_len = max(10, len(v_post) // 10)
    tail = v_post[-tail_len:]
    v_steady = float(np.mean(tail))
    prelim_ref = v_steady if abs(v_steady) > 1e-6 else target_final
    tol = 0.02 * abs(prelim_ref)
    settled = bool(np.all(np.abs(tail - prelim_ref) <= tol))

    # When actively oscillating/unsettled, reference overshoot to target_final so a near-zero
    # oscillation trough in the tail window cannot blow up the percentage denominator.
    ref = prelim_ref if settled else (target_final if abs(target_final) > 1e-6 else prelim_ref)
    v_peak = float(np.max(v_post))
    overshoot_pct = max(0.0, (v_peak - ref) / abs(ref) * 100.0)

    outside = np.where(np.abs(v_post - prelim_ref) > tol)[0]
    if not settled:
        settle_ns = float(t_rel[-1] * 1e9)
    elif len(outside) == 0:
        settle_ns = 0.0
    else:
        settle_idx = min(int(outside[-1]) + 1, len(t_rel) - 1)
        settle_ns = float(t_rel[settle_idx] * 1e9)

    return round(overshoot_pct, 2), round(settle_ns, 1), settled


def sim_opamp_matrix_parasitics(
    rf_ohms_list: Sequence[float] = (2000.0, 10000.0, 22000.0, 47000.0, 100000.0),
    spec: Optional[BoardSpec] = None,
) -> dict:
    """Compare Ideal Custom PCB vs. Back-Annotated CH446Q Matrix-Routed 10x Op-Amp across Rf.

    Routes canonical tiles (``A0=OPA172_OPAMP``, ``A1=PASSIVE_RC_PAIR``, ``AWG1``, ``SCOPE_CH1``)
    through ``AutoRouter`` and instantiates P0.5 ``export_route_subckt()`` netlists, grounding
    ``Rg`` cleanly via the Rev-1 dedicated bay ``GND`` pad (ADR-001). All ``Rf`` cases execute
    in 2 batched ngspice runs (1 ideal, 1 matrix) via ``.control`` ``alter`` sweeps.
    """
    board_spec = spec or build_default_board_spec()
    router = AutoRouter(board_spec)
    tiles = {
        "A0": TILE_LIBRARY["OPA172_OPAMP"],
        "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"],
    }
    nets = [
        LogicalNet("AMP_IN", [("AWG1", "OUT"), ("A0", 3)], max_voltage_v=3.3),
        LogicalNet("AMP_OUT", [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], max_voltage_v=10.0, min_voltage_v=-10.0),
        LogicalNet("AMP_SUM", [("A0", 2), ("A1", 2), ("A1", 3)], max_voltage_v=5.0, min_voltage_v=-5.0),
    ]
    routing = router.route(nets, tiles)
    if not routing.success:
        raise RuntimeError(f"Op-amp canonical routing failed: {routing.failed_nets}")
    alloc_by_name = {a.net_name: a for a in routing.allocations}

    exp_in = export_route_subckt(alloc_by_name["AMP_IN"], board_spec, seated_tiles=tiles, include_inductance=True)
    exp_out = export_route_subckt(alloc_by_name["AMP_OUT"], board_spec, seated_tiles=tiles, include_inductance=True)
    exp_sum = export_route_subckt(alloc_by_name["AMP_SUM"], board_spec, seated_tiles=tiles, include_inductance=True)

    pogo = SWITCH_MODELS["POGO_CONTACT"]
    rf_vals = [float(rf) for rf in rf_ohms_list]
    step_delay_s = 20e-9

    # Run Ideal PCB and Back-Annotated Matrix circuits in ONE batched ngspice subprocess
    out_files: List[str] = []
    ctrl_cmds = ["set wr_singlescale", "set wr_vecnames"]
    for idx, rf in enumerate(rf_vals):
        rg = rf / 9.0
        ac_f = f"ac_{idx}.dat"
        tr_f = f"tran_{idx}.dat"
        out_files.extend([ac_f, tr_f])
        ctrl_cmds.extend(
            [
                f"alter R_f_id = {rf:.6g}",
                f"alter R_g_id = {rg:.6g}",
                f"alter R_f_mx = {rf:.6g}",
                f"alter R_g_mx = {rg:.6g}",
                "ac dec 40 1k 20Meg",
                "let gain_id = vdb(op_out_id)",
                "let phase_id = cph(v(op_out_id))*180/pi",
                "let gain_mx = vdb(scope_out_mx)",
                "let phase_mx = cph(v(scope_out_mx))*180/pi",
                f"wrdata {ac_f} gain_id phase_id gain_mx phase_mx",
                "destroy all",
                "tran 4n 2.5u",
                f"wrdata {tr_f} v(op_out_id) v(scope_out_mx) v(in_src)",
                "destroy all",
            ]
        )

    deck = f"""* Batched 10x Non-Inverting Op-Amp (GBW = 10 MHz): Ideal PCB vs. Back-Annotated CH446Q Matrix
V_in in_src 0 DC 0 AC 1 PULSE(0 0.1 20n 5n 5n 4u 8u)

* --- Ideal Custom PCB Circuit ---
R_src_id in_src awg_id 50
R_in_id awg_id in_pos_id 0.05
C_inp_id in_pos_id 0 1p
E_gain_id g1_id 0 in_pos_id in_neg_id 1e5
R_p1_id g1_id g1_f_id 1k
C_p1_id g1_f_id 0 1.59155u
E_buf1_id g2_id 0 g1_f_id 0 1.0
R_p2_id g2_id g2_f_id 1k
C_p2_id g2_f_id 0 6.366p
E_out_id op_raw_id 0 g2_f_id 0 1.0
R_op_out_id op_raw_id op_out_id 40
C_out_id op_out_id 0 16p
R_scope_id op_out_id 0 1Meg
R_sw_fb_id op_out_id rf_a_id 0.05
R_f_id rf_a_id rf_b_id {rf_vals[0]:.6g}
R_sw_sum_id rf_b_id in_neg_id 0.05
R_g_id in_neg_id gnd_pad_id {rf_vals[0] / 9.0:.6g}
R_bay_gnd_id gnd_pad_id 0 0.05
C_sum_id in_neg_id 0 1p

* --- Back-Annotated P0.5 CH446Q Matrix Circuit (incl. 6-chip C_oss + bus trace C + L) ---
{exp_in.spice_text}
{exp_out.spice_text}
{exp_sum.spice_text}

R_src_mx in_src awg_mx 50
X_amp_in awg_mx in_pos_mx 0 {exp_in.subckt_name}
E_gain_mx g1_mx 0 in_pos_mx in_neg_mx 1e5
R_p1_mx g1_mx g1_f_mx 1k
C_p1_mx g1_f_mx 0 1.59155u
E_buf1_mx g2_mx 0 g1_f_mx 0 1.0
R_p2_mx g2_mx g2_f_mx 1k
C_p2_mx g2_f_mx 0 6.366p
E_out_mx op_raw_mx 0 g2_f_mx 0 1.0
R_op_out_mx op_raw_mx op_out_mx 40
X_amp_out op_out_mx rf_a_mx scope_out_mx 0 {exp_out.subckt_name}
X_amp_sum in_neg_mx rf_b_mx rg_a_mx 0 {exp_sum.subckt_name}
R_scope_mx scope_out_mx 0 1Meg
R_f_mx rf_a_mx rf_b_mx {rf_vals[0]:.6g}
R_g_mx rg_a_mx rg_gnd_mid_mx {rf_vals[0] / 9.0:.6g}
R_bay_gnd_mx rg_gnd_mid_mx rg_gnd_l_mx {pogo.r_on:.6g}
L_bay_gnd_mx rg_gnd_l_mx 0 {pogo.l_nh:.6g}n

.control
{chr(10).join(ctrl_cmds)}
.endc
.end
"""
    batched_res = _run_ngspice_deck(deck, out_files)

    def _extract_pair(idx: int) -> Tuple[dict, dict]:
        _, ac = batched_res[f"ac_{idx}.dat"]
        freq = ac[:, 0]
        _, tr = batched_res[f"tran_{idx}.dat"]
        t_s = tr[:, 0]
        ac_idx = np.linspace(0, len(freq) - 1, 90, dtype=int)
        tr_idx = np.linspace(0, len(t_s) - 1, 140, dtype=int)

        def _pack(gain_db: np.ndarray, phase_deg: np.ndarray, v_out: np.ndarray) -> dict:
            dc_gain = float(gain_db[0])
            peak_gain = float(np.max(gain_db))
            peaking_db = round(max(0.0, peak_gain - dc_gain), 2)
            below = np.where(gain_db <= dc_gain - 3.0)[0]
            bw_mhz = round(float(freq[below[0]] / 1e6), 3) if len(below) > 0 else round(float(freq[-1] / 1e6), 3)
            overshoot_pct, settle_ns, settled = _measure_step_overshoot(t_s, v_out, 1.0, t_delay_s=step_delay_s)
            return {
                "dc_gain_db": round(dc_gain, 2),
                "peaking_db": peaking_db,
                "bw_3db_mhz": bw_mhz,
                "overshoot_pct": overshoot_pct,
                "settle_ns": settle_ns,
                "settled": settled,
                "freq_hz": [round(float(x), 1) for x in freq[ac_idx]],
                "gain_db": [round(float(x), 3) for x in gain_db[ac_idx]],
                "phase_deg": [round(float(x), 2) for x in phase_deg[ac_idx]],
                "time_ns": [round(float(x * 1e9), 2) for x in t_s[tr_idx]],
                "v_step": [round(float(x), 4) for x in v_out[tr_idx]],
            }

        return _pack(ac[:, 1], ac[:, 2], tr[:, 1]), _pack(ac[:, 3], ac[:, 4], tr[:, 2])

    cases: List[dict] = []
    safe_rfs: List[int] = []
    for idx, rf in enumerate(rf_vals):
        rg = rf / 9.0
        m_ideal, m_matrix = _extract_pair(idx)
        dc_gain_err_db = round(abs(m_matrix["dc_gain_db"] - m_ideal["dc_gain_db"]), 3)
        dc_gain_ok = dc_gain_err_db <= 0.5
        stability_ok = (m_matrix["peaking_db"] <= 2.5) and (m_matrix["overshoot_pct"] <= 25.0) and m_matrix["settled"]
        is_safe = bool(dc_gain_ok and stability_ok)
        if is_safe:
            safe_rfs.append(int(rf))

        cases.append(
            {
                "rf_ohm": int(rf),
                "rg_ohm": round(rg, 1),
                "ideal": m_ideal,
                "matrix": m_matrix,
                "dc_gain_error_db": dc_gain_err_db,
                "passes_dc_gain": bool(dc_gain_ok),
                "passes_stability": bool(stability_ok),
                "safe_for_matrix": is_safe,
            }
        )

    if safe_rfs:
        window_str = f"{min(safe_rfs) // 1000}–{max(safe_rfs) // 1000} kOhm"
        rule = (
            f"External CH446Q-routed 10x feedback is constrained on BOTH ends: low Rf (<10 kOhm) "
            f"violates ±0.5 dB DC gain accuracy due to {alloc_by_name['AMP_SUM'].r_series_ohm:.0f} Ohm switch Ron, "
            f"while high Rf (>=47 kOhm) destabilizes on {exp_sum.total_c_pf:.1f} pF summing-node cap. "
            f"Only {window_str} meets both DC accuracy and stability; keep precision Rf/Rg local on the op-amp tile."
        )
    else:
        rule = (
            f"With real {alloc_by_name['AMP_SUM'].r_series_ohm:.0f} Ohm CH446Q switch resistance and "
            f"{exp_sum.total_c_pf:.1f} pF multi-chip summing-node capacitance, NO external matrix-routed Rf "
            f"simultaneously meets ±0.5 dB DC gain accuracy and <=2.5 dB peaking at 10x/10MHz: "
            f"keep precision Rf/Rg feedback dividers local on the op-amp carrier tile."
        )

    return {
        "experiment": "opamp_matrix_parasitics",
        "topology": "10x Non-Inverting Op-Amp (GBW=10MHz, Back-Annotated CH446Q + Bay GND Pad)",
        "sourced_parasitics": {
            "sum_node_resource": alloc_by_name["AMP_SUM"].resource,
            "sum_node_c_total_pf": exp_sum.total_c_pf,
            "sum_node_c_bus_shunt_pf": exp_sum.c_bus_shunt_pf,
            "sum_node_r_series_ohm": alloc_by_name["AMP_SUM"].r_series_ohm,
            "out_node_c_total_pf": exp_out.total_c_pf,
            "bay_gnd_pad_r_ohm": pogo.r_on,
        },
        "cases": cases,
        "engineering_rule": rule,
    }


def sim_i2c_switch_comparison(
    pullup_ohms: float = 2200.0,
    bus_freq_hz: float = 400e3,
    spec: Optional[BoardSpec] = None,
) -> dict:
    """Compare I2C 30%-70% rise time and MCU + 3mA sensor ACK V_OL across routed CH446Q vs. SN74CB3Q.

    Routes a 3-bay bus (MCU + 2 sensors) through ``AutoRouter`` and P0.5 ``export_route_subckt()``
    so switch parasitics, off-state fabric ``C_oss``, and bus trace capacitance are split
    symmetrically across MCU, bus, and sensor ports.
    """
    board_spec = spec or build_default_board_spec()
    router = AutoRouter(board_spec)

    # Canonical routed 3-bay SN74CB3Q OD_BUS0 net vs. CH446Q ABUS0 comparison net
    cb3q_tiles = {
        "D0": TILE_LIBRARY["RP2040_XIAO"],
        "D1": TILE_LIBRARY["BME280_I2C"],
        "D2": TILE_LIBRARY["SHT40_I2C"],
    }
    cb3q_routing = router.route(
        [LogicalNet("I2C_SDA_CB3Q", [("D0", 1), ("D1", 1), ("D2", 1)], net_class="OPEN_DRAIN")],
        cb3q_tiles,
    )
    if not cb3q_routing.success:
        raise RuntimeError(f"CB3Q I2C routing failed: {cb3q_routing.failed_nets}")
    exp_cb3q = export_route_subckt(cb3q_routing.allocations[0], board_spec, seated_tiles=cb3q_tiles)

    ch_tiles = {
        "A0": TILE_LIBRARY["PASSIVE_RC_PAIR"],
        "A1": TILE_LIBRARY["PASSIVE_RC_PAIR"],
        "A2": TILE_LIBRARY["PASSIVE_RC_PAIR"],
    }
    ch_routing = router.route(
        [LogicalNet("I2C_SDA_CH446Q", [("A0", 1), ("A1", 1), ("A2", 1)], net_class="ANALOG_SIGNAL")],
        ch_tiles,
    )
    if not ch_routing.success:
        raise RuntimeError(f"CH446Q I2C routing failed: {ch_routing.failed_nets}")
    exp_ch = export_route_subckt(ch_routing.allocations[0], board_spec, seated_tiles=ch_tiles)

    # NXP UM10204 I2C spec:
    # - 400kHz Fast-Mode: t_r(30%-70%) <= 300ns, standard 3mA sensor ACK sink (R_ack ~ 0.4V/3mA = 133 Ohm)
    # - 1MHz Fast-Mode Plus: t_r(30%-70%) <= 120ns, FM+ sensor ACK sink (R_ack ~ 40 Ohm @ 10mA)
    scenarios = [
        {
            "mode": "400kHz Fast-Mode",
            "freq_hz": float(bus_freq_hz),
            "pullup_ohm": float(pullup_ohms),
            "tr_limit_ns": 300.0,
            "sensor_ack_r_ohm": 133.3,  # 3 mA @ 0.4 V per NXP Fast-Mode spec
            "sensor_ack_label": "3mA_FastMode",
        },
        {
            "mode": "1MHz Fast-Mode Plus",
            "freq_hz": 1e6,
            "pullup_ohm": 680.0,
            "tr_limit_ns": 120.0,
            "sensor_ack_r_ohm": 40.0,   # FM+ low-Ron ACK sink
            "sensor_ack_label": "FM+_10mA",
        },
    ]

    vdd = 3.3
    v_30 = 0.30 * vdd
    v_70 = 0.70 * vdd

    kind_outputs: Dict[str, Dict[int, dict]] = {"CH446Q": {}, "CB3Q": {}}

    for kind, sub_exp in (("CH446Q", exp_ch), ("CB3Q", exp_cb3q)):
        # Batch both speed scenarios into 1 ngspice subprocess per switch family (disjoint circuit blocks)
        blocks: List[str] = []
        ctrl_cmds = ["set wr_singlescale", "set wr_vecnames"]
        out_files: List[str] = []

        for sidx, sc in enumerate(scenarios):
            period_s = 1.0 / sc["freq_hz"]
            tstop_s = period_s * 2.0
            tstep_s = period_s / 500.0
            fname = f"i2c_{kind}_{sidx}.dat"
            out_files.append(fname)

            # Cycle 1 [0..T]: MCU pulls low [0..0.35T], releases [0.35T..1.0T] -> measure MCU V_OL & 30-70% t_r
            # Cycle 2 [T..2T]: Sensor 1 pulls ACK low [1.05T..1.45T], releases [1.45T..2T] -> measure sensor ACK V_OL at MCU
            blocks.append(
                f"""* Scenario {sidx}: {sc['mode']} ({kind})
V_dd_{sidx} vdd_{sidx} 0 DC {vdd}
V_mcu_ctrl_{sidx} mcu_ctrl_{sidx} 0 PULSE(3.3 0 {0.35 * period_s:.9e} 2n 2n {2.0 * period_s:.9e} {4.0 * period_s:.9e})
V_ack_ctrl_{sidx} ack_ctrl_{sidx} 0 PULSE(0 3.3 {1.05 * period_s:.9e} 2n 2n {0.40 * period_s:.9e} {4.0 * period_s:.9e})

* Routed symmetric switch subcircuit (MCU, Sensor1, Sensor2, gnd_ref)
X_bus_{sidx} mcu_pin_{sidx} sen1_pin_{sidx} sen2_pin_{sidx} 0 {sub_exp.subckt_name}

* Pull-up on shared bus/far sensor side so both MCU and Sensor 1 ACK pull current through switches
R_pu_{sidx} vdd_{sidx} sen2_pin_{sidx} {sc['pullup_ohm']:.6g}
C_mcu_{sidx} mcu_pin_{sidx} 0 5p
C_sen1_{sidx} sen1_pin_{sidx} 0 5p
C_sen2_{sidx} sen2_pin_{sidx} 0 5p

* MCU strong open-drain driver (25 Ohm) + Sensor 1 ACK open-drain pulldown ({sc['sensor_ack_r_ohm']:.1f} Ohm)
B_mcu_{sidx} mcu_pin_{sidx} 0 I = (v(mcu_ctrl_{sidx}) > 1.65) ? (v(mcu_pin_{sidx})/25.0) : (v(mcu_pin_{sidx})/10Meg)
B_ack_{sidx} sen1_pin_{sidx} 0 I = (v(ack_ctrl_{sidx}) > 1.65) ? (v(sen1_pin_{sidx})/{sc['sensor_ack_r_ohm']:.6g}) : (v(sen1_pin_{sidx})/10Meg)
"""
            )
            ctrl_cmds.extend(
                [
                    f"tran {tstep_s:.9e} {tstop_s:.9e}",
                    f"wrdata {fname} v(sen1_pin_{sidx}) v(mcu_pin_{sidx}) v(mcu_ctrl_{sidx}) v(ack_ctrl_{sidx})",
                    "destroy all",
                ]
            )

        deck = f"""* Batched I2C Switch Comparison ({kind}) using Back-Annotated P0.5 Subcircuit
{sub_exp.spice_text}
{chr(10).join(blocks)}
.control
{chr(10).join(ctrl_cmds)}
.endc
.end
"""
        parsed = _run_ngspice_deck(deck, out_files)

        for sidx, sc in enumerate(scenarios):
            period_s = 1.0 / sc["freq_hz"]
            _, arr = parsed[f"i2c_{kind}_{sidx}.dat"]
            t_s = arr[:, 0]
            v_sen = arr[:, 1]
            v_mcu = arr[:, 2]

            # 1. MCU active pulldown V_OL measured at far sensor pin
            mcu_low_mask = (t_s >= 0.15 * period_s) & (t_s <= 0.34 * period_s)
            v_ol_mcu = float(np.min(v_sen[mcu_low_mask])) if np.any(mcu_low_mask) else float(np.min(v_sen))

            # 2. Sensor ACK active pulldown V_OL measured back at MCU pin
            ack_low_mask = (t_s >= 1.25 * period_s) & (t_s <= 1.44 * period_s)
            v_ol_ack = float(np.min(v_mcu[ack_low_mask])) if np.any(ack_low_mask) else float(np.min(v_mcu))

            v_ol_worst = max(v_ol_mcu, v_ol_ack)

            # 3. NXP UM10204 30% (0.99V) -> 70% (2.31V) rising edge after MCU release at 0.35*T
            rel_mask = (t_s >= 0.34 * period_s) & (t_s <= 1.0 * period_s)
            t_rel = t_s[rel_mask]
            v_rel = v_sen[rel_mask]
            idx30 = np.where(v_rel >= v_30)[0]
            idx70 = np.where(v_rel >= v_70)[0]
            if len(idx30) > 0 and len(idx70) > 0:
                tr_30_70_ns = float((t_rel[idx70[0]] - t_rel[idx30[0]]) * 1e9)
            else:
                tr_30_70_ns = float((t_rel[-1] - t_rel[0]) * 1e9)

            t_uniform = np.linspace(0.0, float(t_s[-1]), 180)
            v_uniform = np.interp(t_uniform, t_s, v_sen)
            v_mcu_uniform = np.interp(t_uniform, t_s, v_mcu)

            passes_timing = bool(tr_30_70_ns <= sc["tr_limit_ns"])
            passes_vol = bool(v_ol_worst <= 0.4)
            kind_outputs[kind][sidx] = {
                "v_ol_mcu_v": round(v_ol_mcu, 3),
                "v_ol_sensor_ack_v": round(v_ol_ack, 3),
                "v_ol_v": round(v_ol_worst, 3),
                "t_rise_30_70_ns": round(tr_30_70_ns, 1),
                "total_bus_c_pf": round(sub_exp.total_c_pf + 15.0, 2),
                "r_series_ohm": sub_exp.max_pair_r_ohm,
                "passes_timing": passes_timing,
                "passes_vol": passes_vol,
                "passes_i2c_spec": bool(passes_timing and passes_vol),
                "time_ns": [round(float(x * 1e9), 2) for x in t_uniform],
                "v_sda": [round(float(x), 4) for x in v_uniform],
                "v_mcu": [round(float(x), 4) for x in v_mcu_uniform],
            }

    results: List[dict] = []
    for sidx, sc in enumerate(scenarios):
        results.append(
            {
                "mode": sc["mode"],
                "freq_hz": sc["freq_hz"],
                "pullup_ohm": sc["pullup_ohm"],
                "tr_limit_ns": sc["tr_limit_ns"],
                "vol_limit_v": 0.4,
                "sensor_ack_model": sc["sensor_ack_label"],
                "CH446Q": kind_outputs["CH446Q"][sidx],
                "CB3Q": kind_outputs["CB3Q"][sidx],
            }
        )

    return {
        "experiment": "i2c_switch_comparison",
        "rise_time_thresholds": "30%-70% (NXP UM10204)",
        "sourced_parasitics": {
            "CB3Q_resource": exp_cb3q.resource,
            "CB3Q_total_c_pf": exp_cb3q.total_c_pf,
            "CB3Q_r_series_ohm": exp_cb3q.max_pair_r_ohm,
            "CH446Q_resource": exp_ch.resource,
            "CH446Q_total_c_pf": exp_ch.total_c_pf,
            "CH446Q_r_series_ohm": exp_ch.max_pair_r_ohm,
        },
        "scenarios": results,
    }


def sim_psrr_ripple_replay() -> dict:
    """Stage-1 settled buck ripple capture -> batched Stage-2 PSRR replay, AWG/Bias-T, and RC filter.

    - Settles the Stage-1 500 kHz buck for 352 us (> 8 cycles of its 23.2 kHz LC tank resonance)
      before capturing 4 clean steady-state switching cycles (352-360 us).
    - Replays high-resolution PWL (<= 2.5 ns/pt, preserving 5 ns switching edges & ESL ringing).
    - Simulates naive DC, unbuffered 50 Ohm AWG + Bias-T, buffered raw replay, and 10 Ohm / 10 uF
      RC-filtered replay with realistic 10 mA Stage-2 supply current in a single batched deck.
    """
    deck_stage1 = """* Stage 1: 5V Buck Switching Output Stage (500 kHz, 500mA Load, Steady-State Settled)
V_in vin 0 DC 12.0
* PWM switch node (500 kHz, D ~ 0.420 to regulate ~5.0V after 80mOhm DCR drop, 5ns edges)
V_sw sw 0 PULSE(0 12.0 0 5n 5n 840n 2u)
L_buck sw vout_l 4.7u IC=0.50
R_l_dcr vout_l vout 0.08
* Output capacitor with 65mOhm ESR + 2.5nH ESL producing realistic ripple + switching spikes
C_out vout cap_mid 10u IC=5.0
R_esr cap_mid cap_esl 0.065
L_esl cap_esl 0 2.5n
I_load vout 0 DC 0.50

.control
set wr_singlescale
set wr_vecnames
tran 5n 360u 352u uic
wrdata stage1.dat v(vout)
.endc
.end
"""
    s1 = _run_ngspice_deck(deck_stage1, ["stage1.dat"])
    _, arr1 = s1["stage1.dat"]
    t_s1 = arr1[:, 0] - arr1[0, 0]
    v_s1 = arr1[:, 1]

    # Verify steady-state settling across first vs. last switching cycle inside the 8 us window
    c1_mask = t_s1 <= 2.0e-6
    c4_mask = t_s1 >= 6.0e-6
    v_c1_mean = float(np.mean(v_s1[c1_mask])) if np.any(c1_mask) else float(np.mean(v_s1))
    v_c4_mean = float(np.mean(v_s1[c4_mask])) if np.any(c4_mask) else float(np.mean(v_s1))
    startup_drift_mv = round(abs(v_c4_mean - v_c1_mean) * 1000.0, 3)

    v_dc_s1 = float(np.mean(v_s1))
    v_ripple = v_s1 - v_dc_s1

    # High-resolution PWL resampling (dt = 2.5 ns -> 3,201 points across 8 us; preserves 5 ns edges!)
    n_pwl_pts = 3201
    t_pwl = np.linspace(0.0, float(t_s1[-1]), n_pwl_pts)
    v_rip_pwl = np.interp(t_pwl, t_s1, v_ripple)
    pwl_dt_ns = round(float((t_pwl[1] - t_pwl[0]) * 1e9), 3)

    pwl_abs_pairs = " ".join(f"{t:.9e} {5.0 + vr:.6f}" for t, vr in zip(t_pwl, v_rip_pwl))
    pwl_ac_pairs = " ".join(f"{t:.9e} {vr:.6f}" for t, vr in zip(t_pwl, v_rip_pwl))

    i_stage2_a = 0.010  # 10 mA realistic Stage-2 analog pre-amp quiescent + load current
    r_feed_lowz = 0.05
    r_rc_filt = 10.0
    v_lowz_dc_expected = 5.0 - i_stage2_a * r_feed_lowz  # 4.9995 V
    v_bt_dc_expected = 5.0 - i_stage2_a * 0.2            # 4.9980 V
    v_filt_dc_expected = 5.0 - i_stage2_a * r_rc_filt    # 4.9000 V

    # All 4 Stage-2 injection modes run simultaneously in ONE batched ngspice transient pass!
    deck_stage2 = f"""* Stage 2 Batched PSRR Replay (Naive DC, 50 Ohm AWG+Bias-T, Buffered Raw, RC Filtered)
V_sig sig_in 0 DC 1.25

* --- Mode 1: Naive Ideal DC Rail + 10mA Stage-2 Load ---
V_sup_n vdd_src_n 0 DC 5.0
R_feed_n vdd_src_n vdd_n {r_feed_lowz}
C_dec_n vdd_n 0 100n IC={v_lowz_dc_expected}
I_q_n vdd_n 0 DC {i_stage2_a}
B_ac_n ac_n 0 V = v(vdd_n) - {v_lowz_dc_expected}
C_psrr_n ac_n hp_n 1n
R_psrr_n hp_n 0 4.7k
B_out_n out_n 0 V = 2.0*v(sig_in) + 1e-4*v(ac_n) + 0.15*v(hp_n)
R_load_n out_n 0 10k

* --- Mode 2: Unbuffered 50 Ohm AWG + Bias-T Injection (L=100uH, C=10uF) ---
V_psu_bt psu_bt 0 DC 5.0
R_psu_bt psu_bt bt_l 0.2
L_bt bt_l vdd_bt 100u IC={i_stage2_a}
V_awg_bt awg_bt 0 PWL({pwl_ac_pairs})
R_awg_bt awg_bt bt_c 50.0
C_bt bt_c vdd_bt 10u IC={-v_bt_dc_expected}
C_dec_bt vdd_bt 0 100n IC={v_bt_dc_expected}
I_q_bt vdd_bt 0 DC {i_stage2_a}
B_ac_bt ac_bt 0 V = v(vdd_bt) - {v_bt_dc_expected}
C_psrr_bt ac_bt hp_bt 1n
R_psrr_bt hp_bt 0 4.7k
B_out_bt out_bt 0 V = 2.0*v(sig_in) + 1e-4*v(ac_bt) + 0.15*v(hp_bt)
R_load_bt out_bt 0 10k

* --- Mode 3: Low-Z Buffered Ripple Replay (Active Power Buffer) + 10mA Load ---
V_sup_r vdd_src_r 0 PWL({pwl_abs_pairs})
R_feed_r vdd_src_r vdd_r {r_feed_lowz}
C_dec_r vdd_r 0 100n IC={v_lowz_dc_expected}
I_q_r vdd_r 0 DC {i_stage2_a}
B_ac_r ac_r 0 V = v(vdd_r) - {v_lowz_dc_expected}
C_psrr_r ac_r hp_r 1n
R_psrr_r hp_r 0 4.7k
B_out_r out_r 0 V = 2.0*v(sig_in) + 1e-4*v(ac_r) + 0.15*v(hp_r)
R_load_r out_r 0 10k

* --- Mode 4: Buffered Ripple + 10 Ohm / 10 uF RC Rail Filter Tile + 10mA Load ---
V_sup_f vdd_src_f 0 PWL({pwl_abs_pairs})
R_feed_f vdd_src_f vdd_f {r_rc_filt}
C_filt_f vdd_f 0 10u IC={v_filt_dc_expected}
C_dec_f vdd_f 0 100n IC={v_filt_dc_expected}
I_q_f vdd_f 0 DC {i_stage2_a}
B_ac_f ac_f 0 V = v(vdd_f) - {v_filt_dc_expected}
C_psrr_f ac_f hp_f 1n
R_psrr_f hp_f 0 4.7k
B_out_f out_f 0 V = 2.0*v(sig_in) + 1e-4*v(ac_f) + 0.15*v(hp_f)
R_load_f out_f 0 10k

.control
set wr_singlescale
set wr_vecnames
tran 5n {t_pwl[-1]:.9e} {0.25 * t_pwl[-1]:.9e} uic
wrdata stage2.dat v(vdd_r) v(vdd_f) v(vdd_bt) v(out_n) v(out_r) v(out_f) v(out_bt)
.endc
.end
"""
    s2 = _run_ngspice_deck(deck_stage2, ["stage2.dat"])["stage2.dat"][1]

    def pp_mv(vec: np.ndarray) -> float:
        return round(float((np.max(vec) - np.min(vec)) * 1000.0), 3)

    t_s2 = s2[:, 0]
    vdd_r = s2[:, 1]
    vdd_f = s2[:, 2]
    vdd_bt = s2[:, 3]
    out_n = s2[:, 4]
    out_r = s2[:, 5]
    out_f = s2[:, 6]
    out_bt = s2[:, 7]

    raw_rail_mvpp = pp_mv(vdd_r)
    bt_rail_mvpp = pp_mv(vdd_bt)
    awg_biast_atten_db = round(
        20.0 * math.log10(max(1e-6, raw_rail_mvpp) / max(1e-6, bt_rail_mvpp)), 1
    )
    rc_filter_dc_drop_mv = round(float((np.mean(vdd_r) - np.mean(vdd_f)) * 1000.0), 2)

    t_start = float(t_s2[0])
    t_end = float(t_s2[-1])
    t_common = np.linspace(t_start, t_end, 160)
    t_plot_us = [round(float((t - t_start) * 1e6), 3) for t in t_common]

    return {
        "experiment": "psrr_ripple_replay",
        "stage1_settle_us": 352.0,
        "stage1_startup_drift_mv": startup_drift_mv,
        "pwl_num_points": n_pwl_pts,
        "pwl_dt_ns": pwl_dt_ns,
        "stage2_load_ma": round(i_stage2_a * 1000.0, 1),
        "stage1_vdc_v": round(v_dc_s1, 3),
        "stage1_ripple_vpp_mv": pp_mv(v_s1),
        "awg_biast_unbuffered_rail_mvpp": bt_rail_mvpp,
        "awg_biast_attenuation_db": awg_biast_atten_db,
        "awg_buffer_required": bool(awg_biast_atten_db > 3.0),
        "rc_filter_dc_drop_mv": rc_filter_dc_drop_mv,
        "naive_dc_output_noise_mvpp": pp_mv(out_n),
        "awg_biast_output_noise_mvpp": pp_mv(out_bt),
        "injected_raw_output_noise_mvpp": pp_mv(out_r),
        "filtered_output_noise_mvpp": pp_mv(out_f),
        "attenuation_db": round(
            20.0 * math.log10(max(1e-6, pp_mv(out_r)) / max(1e-6, pp_mv(out_f))), 1
        ),
        "waveforms": {
            "time_us": t_plot_us,
            "stage1_rail_v": [round(float(x), 4) for x in np.interp(t_common, t_s2, vdd_r)],
            "awg_biast_rail_v": [round(float(x), 4) for x in np.interp(t_common, t_s2, vdd_bt)],
            "filtered_rail_v": [round(float(x), 4) for x in np.interp(t_common, t_s2, vdd_f)],
            "naive_amp_out_v": [round(float(x), 5) for x in np.interp(t_common, t_s2, out_n)],
            "raw_amp_out_v": [round(float(x), 5) for x in np.interp(t_common, t_s2, out_r)],
            "filtered_amp_out_v": [round(float(x), 5) for x in np.interp(t_common, t_s2, out_f)],
        },
    }
