# Verdict uncertainty: validation on the golden circuits

Evidence for [ADR-005](../ADR-005-verdict-uncertainty.md). Each golden circuit
(`virtual-bench/tests/golden_circuits.py`, quick set) is evaluated with **switch corners** on: every board deck runs at
the model's switch resistance and again with every CH446Q and ADG1414 at its 25 °C typical and its 85 °C maximum.
The script then recomputes the `U` Studio gives **without** corners (the linear estimate) and checks:

- **Covered:** both corner results lie inside `Δ ± U` of the estimate.
- **Contradicted:** the estimate gives a confident PASS, WARN or FAIL, but a corner reads a different verdict on
  the bare 2 % / 10 % band. This is the failure that matters; it must be 0.

Reproduce (ngspice 47, about 4 minutes per pair of profiles):

```bash
cd virtual-bench
python scripts/uncertainty_report.py --markdown main.md                                    # rev1 + tessera-24
python scripts/uncertainty_report.py --profiles tessera-24-modular,tessera-24-a4 --markdown holdout.md
```

The script exits 1 if any verdict is contradicted. `Bare band` is the old verdict; `Rule, no corners` is what
Studio shows by default; `Rule, with corners` is what it shows with **Switch corners** ticked.

## Summary

| Run | Rows with a board run | Covered | Contradicted | INCONCLUSIVE without corners | INCONCLUSIVE with corners |
|---|---|---|---|---|---|
| rev1 + tessera-24 (used to set the 1.5 allowance) | 163 | 158 (97 %) | 0 | 49 (30 %) | 27 (17 %) |
| tessera-24-modular + tessera-24-a4 (held out) | 162 | 154 (95 %) | 0 | 50 (31 %) | 30 (19 %) |

`buck_esr_ripple` does not fit any of these boards and has no rows. Without the 1.5 allowance on the switch term
the first run covered 149 of 163 rows (91 %) with 2 contradictions.

## Dual-fan demo

`docs/designs/dual-fan-demo` on tessera-24 with the five no-tile parts reserved as blank tiles
(`virtual-bench/tests/dual_fan_ref.py`), ngspice 47, the full 32 ms run. Studio's default 20 MHz band with switch
corners took 2086 s, against about 1300 s without corners (two evaluations shared a 4-core machine).

S1 has no rows here: both its runs stopped with "timestep too small" at 31.28 ms on `V_BND_tc_p`, the coupling
port from PR 122 (`CPAR fan2_n tc_p` driven by an ideal source). That is fixed since; the cause and S1's rows are in
[its write-up](../investigations/2026-12-dual-fan-s1-breakpoints.md). S2's rows below did not change with the fix.

S2, the rows whose verdict changes, or that are not a PASS (20 MHz band):

| Row | Δ % | Bare band | U % (estimate) | Rule, estimate | Δ at typ / hot R_on % | U % (corners) | Rule, corners |
|---|---|---|---|---|---|---|---|
| v12_pp | −5.39 | WARN | 3.9 | PASS/WARN? | −5.27 / −5.24 | 1.6 | WARN |
| duty2_s2 | +1.79 | PASS | 1.07 | PASS/WARN? | +1.15 / +2.26 | 0.82 | PASS/WARN? |
| duty2_s3 | +2.46 | WARN | 1.49 | PASS/WARN? | +1.64 / +3.10 | 1.04 | PASS/WARN? |
| v(pwm2) waveform (NRMSE) | 5.62 | WARN | 2.8 | WARN | 4.66 / 6.25 | 1.8 | WARN |
| temp_amp_pp_s1 | +146 | FAIL | 78 | FAIL | +111 / +173 | 41 | FAIL |
| temp_amp_pp_s4 | +975 | FAIL | 518 | FAIL | +561 / +1291 | 479 | FAIL |
| temp_out_pp_s4 | +3421 | FAIL | 1789 | FAIL | +2527 / +4303 | 1035 | FAIL |

The other 27 rows are PASS on every reading. The corners stay inside the estimate on all 34 rows, and no confident
verdict flips. The three INA ripple rows are known failures (PR 122 write-up); a large U does not rescue them.

Full band (no corners): `v12_pp` is +29.87 % (FAIL on the bare band) and becomes `INCONCLUSIVE (PASS–FAIL)` with
U = 44 %. A 1 ns spike at 14.6 ms in the board run adds 35 % of the reference above 20 MHz (u = 20 %); the switch
term (u = 7.6 %) counts the same spike again inside the board's Δ. The other rows read as in the 20 MHz table.

## rev1 + tessera-24

| Circuit | Profile | Row | Δ % | U % (no corners) | Δ at typ / hot R_on % | Covered | Bare band | Rule, no corners | Rule, with corners |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rc_lowpass | rev1 | in_pp | -2.40 | 1.29 | -2.43 / -2.37 | yes | WARN | INCONCLUSIVE | WARN |
| rc_lowpass | rev1 | out_pp | -13.50 | 7.20 | -10.46 / -15.59 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_lowpass | rev1 | gain | -11.38 | 6.07 | -8.23 / -13.55 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_lowpass | rev1 | tdelay | -1.84 | 0.99 | -0.90 / -2.71 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass | rev1 | phase_deg | +1.84 | 0.99 | +0.90 / +2.71 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass | tessera-24 | in_pp | -2.40 | 1.29 | -2.43 / -2.37 | yes | WARN | INCONCLUSIVE | WARN |
| rc_lowpass | tessera-24 | out_pp | -13.52 | 7.21 | -10.48 / -15.61 | yes | FAIL | INCONCLUSIVE | FAIL |
| rc_lowpass | tessera-24 | gain | -11.40 | 6.08 | -8.25 / -13.57 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_lowpass | tessera-24 | tdelay | -1.82 | 0.98 | -0.88 / -2.69 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass | tessera-24 | phase_deg | +1.82 | 0.98 | +0.88 / +2.69 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | rev1 | in_pp | -0.25 | 0.21 | -0.25 / -0.25 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | rev1 | out_pp | -1.86 | 1.01 | -1.47 / -2.15 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | rev1 | gain | -1.61 | 0.88 | -1.22 / -1.91 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | rev1 | tdelay | +0.40 | 0.27 | +0.41 / +0.39 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | rev1 | phase_deg | -0.40 | 0.27 | -0.41 / -0.39 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | tessera-24 | in_pp | -0.25 | 0.21 | -0.25 / -0.25 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | tessera-24 | out_pp | -2.04 | 1.10 | -1.65 / -2.33 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | tessera-24 | gain | -1.79 | 0.97 | -1.40 / -2.08 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | tessera-24 | tdelay | +0.62 | 0.37 | +0.63 / +0.60 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | tessera-24 | phase_deg | -0.62 | 0.37 | -0.63 / -0.60 | yes | PASS | PASS | PASS |
| rc_highpass | rev1 | in_pp | -2.39 | 1.29 | -2.43 / -2.36 | yes | WARN | INCONCLUSIVE | WARN |
| rc_highpass | rev1 | out_pp | -3.06 | 1.64 | -2.79 / -3.31 | yes | WARN | INCONCLUSIVE | WARN |
| rc_highpass | rev1 | gain | -0.68 | 0.40 | -0.37 / -0.97 | yes | PASS | PASS | PASS |
| rc_highpass | rev1 | tlead | -14.63 | 7.80 | -10.54 / -17.50 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_highpass | rev1 | phase_deg | -14.63 | 7.80 | -10.54 / -17.50 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_highpass | tessera-24 | in_pp | -2.39 | 1.29 | -2.43 / -2.36 | yes | WARN | INCONCLUSIVE | WARN |
| rc_highpass | tessera-24 | out_pp | -3.07 | 1.65 | -2.80 / -3.32 | yes | WARN | INCONCLUSIVE | WARN |
| rc_highpass | tessera-24 | gain | -0.70 | 0.41 | -0.38 / -0.98 | yes | PASS | PASS | PASS |
| rc_highpass | tessera-24 | tlead | -14.66 | 7.81 | -10.56 / -17.52 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_highpass | tessera-24 | phase_deg | -14.66 | 7.81 | -10.56 / -17.52 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rlc_series | rev1 | in_pp | -23.62 | 12.59 | -29.13 / -20.69 | yes | FAIL | FAIL | FAIL |
| rlc_series | rev1 | i_pp | -85.06 | 45.33 | -81.58 / -86.91 | yes | FAIL | FAIL | FAIL |
| rlc_series | rev1 | vc_pp | -85.06 | 45.33 | -81.58 / -86.91 | yes | FAIL | FAIL | FAIL |
| rlc_series | rev1 | gain_r | -80.44 | 42.87 | -74.01 / -83.50 | yes | FAIL | FAIL | FAIL |
| rlc_series | rev1 | q | -80.44 | 42.87 | -74.01 / -83.50 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24 | in_pp | -23.62 | 12.59 | -29.13 / -20.69 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24 | i_pp | -85.06 | 45.33 | -81.58 / -86.91 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24 | vc_pp | -85.06 | 45.33 | -81.58 / -86.91 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24 | gain_r | -80.44 | 42.87 | -74.01 / -83.50 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24 | q | -80.44 | 42.87 | -74.01 / -83.50 | yes | FAIL | FAIL | FAIL |
| divider_loaded | rev1 | vout | -0.43 | 0.28 | -0.30 / -0.53 | yes | PASS | PASS | PASS |
| divider_loaded | rev1 | iload | +0.43 | 0.28 | +0.30 / +0.53 | yes | PASS | PASS | PASS |
| divider_loaded | tessera-24 | vout | -0.43 | 0.28 | -0.30 / -0.53 | yes | PASS | PASS | PASS |
| divider_loaded | tessera-24 | iload | +0.43 | 0.28 | +0.30 / +0.53 | yes | PASS | PASS | PASS |
| opamp_inverting | rev1 | in_pp | -4.24 | 2.26 | -4.39 / -4.13 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | rev1 | out_pp | -15.26 | 8.13 | -12.28 / -17.36 | yes | FAIL | INCONCLUSIVE | FAIL |
| opamp_inverting | rev1 | gain | +11.51 | 6.13 | +8.26 / +13.80 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| opamp_inverting | rev1 | hf_in_pp | -2.49 | 1.34 | -2.53 / -2.47 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | rev1 | hf_out_pp | -7.12 | 3.80 | -5.17 / -8.55 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | rev1 | gain_at_bw | -4.75 | 2.54 | -2.71 / -6.24 | yes | WARN | WARN | WARN |
| opamp_inverting | tessera-24 | in_pp | -4.24 | 2.26 | -4.39 / -4.13 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | tessera-24 | out_pp | -15.26 | 8.13 | -12.28 / -17.36 | yes | FAIL | INCONCLUSIVE | FAIL |
| opamp_inverting | tessera-24 | gain | +11.51 | 6.13 | +8.26 / +13.80 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| opamp_inverting | tessera-24 | hf_in_pp | -2.51 | 1.35 | -2.54 / -2.47 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | tessera-24 | hf_out_pp | -5.87 | 3.13 | -3.86 / -7.32 | yes | WARN | WARN | WARN |
| opamp_inverting | tessera-24 | gain_at_bw | -3.45 | 1.85 | -1.35 / -4.96 | no | WARN | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| opamp_noninverting | rev1 | in_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | rev1 | out_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | rev1 | gain | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | rev1 | hf_in_pp | -0.12 | 0.18 | -0.11 / -0.13 | yes | PASS | PASS | PASS |
| opamp_noninverting | rev1 | hf_out_pp | +1.87 | 1.01 | +1.95 / +1.81 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| opamp_noninverting | rev1 | gain_at_bw | +2.00 | 1.08 | +2.06 / +1.94 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| opamp_noninverting | tessera-24 | in_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24 | out_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24 | gain | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24 | hf_in_pp | -0.20 | 0.20 | -0.17 / -0.23 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24 | hf_out_pp | +3.15 | 1.69 | +3.28 / +3.04 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_noninverting | tessera-24 | gain_at_bw | +3.36 | 1.80 | +3.45 / +3.28 | yes | WARN | INCONCLUSIVE | WARN |
| sallen_key_lp | rev1 | in_pp | -0.26 | 0.21 | -0.26 / -0.26 | yes | PASS | PASS | PASS |
| sallen_key_lp | rev1 | out_pp | -3.98 | 2.13 | -3.20 / -4.56 | yes | WARN | INCONCLUSIVE | WARN |
| sallen_key_lp | rev1 | gain | -3.73 | 2.00 | -2.95 / -4.31 | yes | WARN | INCONCLUSIVE | WARN |
| sallen_key_lp | rev1 | tdelay | +1.09 | 0.60 | +0.92 / +1.21 | yes | PASS | PASS | PASS |
| sallen_key_lp | rev1 | phase_deg | -1.09 | 0.60 | -0.92 / -1.21 | yes | PASS | PASS | PASS |
| sallen_key_lp | tessera-24 | in_pp | -0.26 | 0.21 | -0.26 / -0.26 | yes | PASS | PASS | PASS |
| sallen_key_lp | tessera-24 | out_pp | -4.52 | 2.41 | -3.74 / -5.10 | yes | WARN | WARN | WARN |
| sallen_key_lp | tessera-24 | gain | -4.27 | 2.28 | -3.49 / -4.85 | yes | WARN | INCONCLUSIVE | WARN |
| sallen_key_lp | tessera-24 | tdelay | +1.33 | 0.73 | +1.16 / +1.45 | yes | PASS | INCONCLUSIVE | PASS |
| sallen_key_lp | tessera-24 | phase_deg | -1.33 | 0.73 | -1.16 / -1.45 | yes | PASS | INCONCLUSIVE | PASS |
| filter_chain | rev1 | in_pp | -0.25 | 0.21 | -0.25 / -0.25 | yes | PASS | PASS | PASS |
| filter_chain | rev1 | v(s1) waveform | +1.20 | 0.62 | +0.97 / +1.37 | yes | PASS | PASS | PASS |
| filter_chain | rev1 | s2_pp | -6.29 | 3.35 | -5.06 / -7.21 | yes | WARN | WARN | WARN |
| filter_chain | rev1 | v(s2) waveform | +2.59 | 1.35 | +2.20 / +2.88 | yes | WARN | INCONCLUSIVE | WARN |
| filter_chain | rev1 | out_avg | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| filter_chain | rev1 | out_pp | -0.01 | 0.16 | -0.01 / -0.01 | yes | PASS | PASS | PASS |
| filter_chain | tessera-24 | out_avg | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| filter_chain | tessera-24 | out_pp | -8.89 | 4.74 | -7.51 / -9.91 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| filter_chain | tessera-24 | in_pp | -0.25 | 0.21 | -0.25 / -0.25 | yes | PASS | PASS | PASS |
| filter_chain | tessera-24 | gain_f0 | -8.66 | 4.62 | -7.28 / -9.69 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| filter_chain | tessera-24 | s2_pp | -9.51 | 5.07 | -7.94 / -10.66 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| ina_3opamp | rev1 | dp_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | rev1 | dout_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | rev1 | gain | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | rev1 | cm_in_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | rev1 | cm_out_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | rev1 | cmrr_db | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24 | dp_pp | -0.00 | 0.16 | -0.00 / -0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24 | dout_pp | +0.00 | 0.16 | -0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24 | gain | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24 | cm_in_pp | -0.00 | 0.16 | -0.00 / -0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24 | cm_out_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24 | cmrr_db | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| diode_clipper | rev1 | vmax | -1.19 | 0.66 | -0.94 / -1.37 | yes | PASS | PASS | PASS |
| diode_clipper | rev1 | vmin | +1.19 | 0.66 | +0.94 / +1.37 | yes | PASS | PASS | PASS |
| diode_clipper | tessera-24 | vmax | -1.19 | 0.66 | -0.94 / -1.37 | yes | PASS | PASS | PASS |
| diode_clipper | tessera-24 | vmin | +1.19 | 0.66 | +0.94 / +1.37 | yes | PASS | PASS | PASS |
| bjt_ce_bias | rev1 | vc | -0.62 | 0.37 | -0.43 / -0.76 | yes | PASS | PASS | PASS |
| bjt_ce_bias | rev1 | ve | -1.00 | 0.56 | -0.70 / -1.23 | yes | PASS | PASS | PASS |
| bjt_ce_bias | rev1 | ic | +2.28 | 1.23 | +1.58 / +2.80 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| bjt_ce_bias | rev1 | out_pp | -68.56 | 36.54 | -61.05 / -72.33 | yes | FAIL | FAIL | FAIL |
| bjt_ce_bias | rev1 | in_pp | -0.85 | 0.48 | -0.90 / -0.83 | yes | PASS | PASS | PASS |
| bjt_ce_bias | rev1 | gain | +68.29 | 36.39 | +60.69 / +72.10 | yes | FAIL | FAIL | FAIL |
| bjt_ce_bias | tessera-24 | vc | -0.62 | 0.37 | -0.43 / -0.76 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24 | ve | -1.00 | 0.56 | -0.70 / -1.23 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24 | ic | +2.28 | 1.23 | +1.58 / +2.80 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| bjt_ce_bias | tessera-24 | out_pp | -68.56 | 36.54 | -61.05 / -72.33 | yes | FAIL | FAIL | FAIL |
| bjt_ce_bias | tessera-24 | in_pp | -0.85 | 0.48 | -0.90 / -0.83 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24 | gain | +68.29 | 36.39 | +60.69 / +72.10 | yes | FAIL | FAIL | FAIL |
| ne555_astable | rev1 | period | +0.03 | 0.16 | +0.41 / -0.24 | no | PASS | PASS | PASS |
| ne555_astable | rev1 | freq | -0.03 | 0.16 | -0.41 / +0.24 | no | PASS | PASS | PASS |
| ne555_astable | rev1 | thigh | +0.26 | 0.21 | +0.66 / +0.13 | no | PASS | PASS | PASS |
| ne555_astable | rev1 | duty | +0.23 | 0.20 | +0.25 / +0.37 | yes | PASS | PASS | PASS |
| ne555_astable | tessera-24 | period | +0.88 | 0.50 | +1.28 / +0.68 | yes | PASS | PASS | PASS |
| ne555_astable | tessera-24 | freq | -0.88 | 0.49 | -1.27 / -0.67 | yes | PASS | PASS | PASS |
| ne555_astable | tessera-24 | thigh | +1.18 | 0.65 | +1.57 / +1.05 | yes | PASS | PASS | PASS |
| ne555_astable | tessera-24 | duty | +0.29 | 0.23 | +0.29 / +0.37 | yes | PASS | PASS | PASS |
| counter4 | rev1 | p0 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | rev1 | f0 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | rev1 | p3 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | rev1 | f3 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24 | p0 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24 | f0 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24 | p3 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24 | f3 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| pwm_rc_ripple | rev1 | vavg | -0.00 | 0.16 | -0.00 / -0.00 | yes | PASS | PASS | PASS |
| pwm_rc_ripple | rev1 | ripple_pp | +48.06 | 25.61 | +33.32 / +58.97 | yes | FAIL | FAIL | FAIL |
| pwm_rc_ripple | tessera-24 | vavg | -0.00 | 0.16 | -0.00 / -0.00 | yes | PASS | PASS | PASS |
| pwm_rc_ripple | tessera-24 | ripple_pp | +47.99 | 25.57 | +33.25 / +58.89 | yes | FAIL | FAIL | FAIL |
| pwm_rc_ripple_1k | rev1 | vavg | -0.01 | 0.16 | -0.01 / -0.01 | yes | PASS | PASS | PASS |
| pwm_rc_ripple_1k | rev1 | ripple_pp | +382.20 | 203.69 | +280.18 / +451.05 | yes | FAIL | FAIL | FAIL |
| pwm_rc_ripple_1k | tessera-24 | vavg | -0.01 | 0.16 | -0.01 / -0.01 | yes | PASS | PASS | PASS |
| pwm_rc_ripple_1k | tessera-24 | ripple_pp | +382.18 | 203.68 | +280.16 / +451.03 | yes | FAIL | FAIL | FAIL |
| pulsed_load_bank | rev1 | vavg | -65.02 | 34.65 | -43.81 / -81.16 | yes | FAIL | FAIL | FAIL |
| pulsed_load_bank | rev1 | ripple_pp | +70853.08 | 37760.35 | +49974.99 / +86414.64 | yes | FAIL | FAIL | FAIL |
| pulsed_load_bank | tessera-24 | vavg | -65.02 | 34.65 | -43.81 / -81.16 | yes | FAIL | FAIL | FAIL |
| pulsed_load_bank | tessera-24 | ripple_pp | +70853.08 | 37760.35 | +49933.23 / +86431.71 | yes | FAIL | FAIL | FAIL |
| buck_esr_ripple | rev1 | — | | | | | | | does not fit |
| buck_esr_ripple | tessera-24 | — | | | | | | | does not fit |
| boost_openloop | rev1 | vout | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | rev1 | ripple_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | rev1 | il_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | tessera-24 | vout | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | tessera-24 | ripple_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | tessera-24 | il_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_slew | rev1 | t_slew | +0.65 | 0.38 | +0.45 / +0.81 | yes | PASS | PASS | PASS |
| opamp_slew | rev1 | slew_v_per_us | -0.65 | 0.38 | -0.45 / -0.81 | yes | PASS | PASS | PASS |
| opamp_slew | rev1 | t_rise | -14.25 | 7.59 | -18.40 / -10.96 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| opamp_slew | tessera-24 | t_slew | +0.78 | 0.45 | +0.51 / +1.00 | yes | PASS | PASS | PASS |
| opamp_slew | tessera-24 | slew_v_per_us | -0.78 | 0.44 | -0.51 / -0.99 | yes | PASS | PASS | PASS |
| opamp_slew | tessera-24 | t_rise | -3.39 | 1.81 | -9.20 / +0.96 | no | WARN | INCONCLUSIVE | INCONCLUSIVE (PASS–FAIL) |
| schmitt_trigger | rev1 | vth_hi | +0.05 | 0.17 | +0.04 / +0.06 | yes | PASS | PASS | PASS |
| schmitt_trigger | rev1 | vth_lo | -0.07 | 0.17 | -0.06 / -0.08 | yes | PASS | PASS | PASS |
| schmitt_trigger | rev1 | hyst | +0.67 | 0.39 | +0.54 / +0.75 | yes | PASS | PASS | PASS |
| schmitt_trigger | tessera-24 | vth_hi | +0.05 | 0.17 | +0.05 / +0.06 | yes | PASS | PASS | PASS |
| schmitt_trigger | tessera-24 | vth_lo | -0.08 | 0.17 | -0.07 / -0.09 | yes | PASS | PASS | PASS |
| schmitt_trigger | tessera-24 | hyst | +0.72 | 0.42 | +0.61 / +0.81 | yes | PASS | PASS | PASS |

## tessera-24-modular + tessera-24-a4 (held out)

| Circuit | Profile | Row | Δ % | U % (no corners) | Δ at typ / hot R_on % | Covered | Bare band | Rule, no corners | Rule, with corners |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| rc_lowpass | tessera-24-modular | in_pp | -2.40 | 1.29 | -2.43 / -2.37 | yes | WARN | INCONCLUSIVE | WARN |
| rc_lowpass | tessera-24-modular | out_pp | -13.50 | 7.20 | -10.46 / -15.59 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_lowpass | tessera-24-modular | gain | -11.38 | 6.07 | -8.23 / -13.55 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_lowpass | tessera-24-modular | tdelay | -1.84 | 0.99 | -0.90 / -2.71 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass | tessera-24-modular | phase_deg | +1.84 | 0.99 | +0.90 / +2.71 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass | tessera-24-a4 | in_pp | -2.40 | 1.29 | -2.43 / -2.37 | yes | WARN | INCONCLUSIVE | WARN |
| rc_lowpass | tessera-24-a4 | out_pp | -13.50 | 7.20 | -10.46 / -15.59 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_lowpass | tessera-24-a4 | gain | -11.38 | 6.07 | -8.23 / -13.55 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_lowpass | tessera-24-a4 | tdelay | -1.84 | 0.99 | -0.90 / -2.71 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass | tessera-24-a4 | phase_deg | +1.84 | 0.99 | +0.90 / +2.71 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | tessera-24-modular | in_pp | -0.25 | 0.21 | -0.25 / -0.25 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | tessera-24-modular | out_pp | -1.84 | 0.99 | -1.45 / -2.13 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | tessera-24-modular | gain | -1.59 | 0.86 | -1.20 / -1.88 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | tessera-24-modular | tdelay | +0.37 | 0.26 | +0.38 / +0.36 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | tessera-24-modular | phase_deg | -0.37 | 0.26 | -0.38 / -0.36 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | tessera-24-a4 | in_pp | -0.25 | 0.21 | -0.25 / -0.25 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | tessera-24-a4 | out_pp | -1.84 | 0.99 | -1.45 / -2.13 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | tessera-24-a4 | gain | -1.59 | 0.86 | -1.20 / -1.88 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| rc_lowpass_10k | tessera-24-a4 | tdelay | +0.37 | 0.26 | +0.38 / +0.36 | yes | PASS | PASS | PASS |
| rc_lowpass_10k | tessera-24-a4 | phase_deg | -0.37 | 0.26 | -0.38 / -0.36 | yes | PASS | PASS | PASS |
| rc_highpass | tessera-24-modular | in_pp | -2.39 | 1.29 | -2.43 / -2.36 | yes | WARN | INCONCLUSIVE | WARN |
| rc_highpass | tessera-24-modular | out_pp | -3.06 | 1.64 | -2.78 / -3.30 | yes | WARN | INCONCLUSIVE | WARN |
| rc_highpass | tessera-24-modular | gain | -0.68 | 0.40 | -0.36 / -0.96 | yes | PASS | PASS | PASS |
| rc_highpass | tessera-24-modular | tlead | -14.63 | 7.80 | -10.54 / -17.50 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_highpass | tessera-24-modular | phase_deg | -14.63 | 7.80 | -10.54 / -17.50 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_highpass | tessera-24-a4 | in_pp | -2.39 | 1.29 | -2.43 / -2.36 | yes | WARN | INCONCLUSIVE | WARN |
| rc_highpass | tessera-24-a4 | out_pp | -3.05 | 1.64 | -2.78 / -3.30 | yes | WARN | INCONCLUSIVE | WARN |
| rc_highpass | tessera-24-a4 | gain | -0.68 | 0.40 | -0.36 / -0.96 | yes | PASS | PASS | PASS |
| rc_highpass | tessera-24-a4 | tlead | -14.63 | 7.80 | -10.53 / -17.50 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rc_highpass | tessera-24-a4 | phase_deg | -14.63 | 7.80 | -10.53 / -17.50 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| rlc_series | tessera-24-modular | in_pp | -23.62 | 12.59 | -29.13 / -20.69 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-modular | i_pp | -85.06 | 45.33 | -81.58 / -86.92 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-modular | vc_pp | -85.06 | 45.33 | -81.58 / -86.92 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-modular | gain_r | -80.44 | 42.87 | -74.01 / -83.50 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-modular | q | -80.44 | 42.87 | -74.01 / -83.50 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-a4 | in_pp | -23.62 | 12.59 | -29.13 / -20.69 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-a4 | i_pp | -85.06 | 45.33 | -81.58 / -86.91 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-a4 | vc_pp | -85.06 | 45.33 | -81.58 / -86.91 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-a4 | gain_r | -80.44 | 42.87 | -74.01 / -83.50 | yes | FAIL | FAIL | FAIL |
| rlc_series | tessera-24-a4 | q | -80.44 | 42.87 | -74.01 / -83.50 | yes | FAIL | FAIL | FAIL |
| divider_loaded | tessera-24-modular | vout | -0.43 | 0.28 | -0.30 / -0.53 | yes | PASS | PASS | PASS |
| divider_loaded | tessera-24-modular | iload | +0.43 | 0.28 | +0.30 / +0.53 | yes | PASS | PASS | PASS |
| divider_loaded | tessera-24-a4 | vout | -0.43 | 0.28 | -0.30 / -0.53 | yes | PASS | PASS | PASS |
| divider_loaded | tessera-24-a4 | iload | +0.43 | 0.28 | +0.30 / +0.53 | yes | PASS | PASS | PASS |
| opamp_inverting | tessera-24-modular | in_pp | -4.24 | 2.26 | -4.39 / -4.13 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | tessera-24-modular | out_pp | -15.26 | 8.13 | -12.28 / -17.36 | yes | FAIL | INCONCLUSIVE | FAIL |
| opamp_inverting | tessera-24-modular | gain | +11.51 | 6.14 | +8.26 / +13.80 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| opamp_inverting | tessera-24-modular | hf_in_pp | -2.62 | 1.41 | -2.63 / -2.62 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | tessera-24-modular | hf_out_pp | -7.17 | 3.83 | -5.18 / -8.63 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | tessera-24-modular | gain_at_bw | -4.67 | 2.49 | -2.62 / -6.17 | yes | WARN | WARN | WARN |
| opamp_inverting | tessera-24-a4 | in_pp | -4.24 | 2.26 | -4.39 / -4.13 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | tessera-24-a4 | out_pp | -15.26 | 8.13 | -12.28 / -17.36 | yes | FAIL | INCONCLUSIVE | FAIL |
| opamp_inverting | tessera-24-a4 | gain | +11.51 | 6.13 | +8.26 / +13.80 | yes | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| opamp_inverting | tessera-24-a4 | hf_in_pp | -2.59 | 1.39 | -2.61 / -2.58 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | tessera-24-a4 | hf_out_pp | -7.12 | 3.80 | -5.14 / -8.56 | yes | WARN | INCONCLUSIVE | WARN |
| opamp_inverting | tessera-24-a4 | gain_at_bw | -4.65 | 2.48 | -2.60 / -6.14 | yes | WARN | WARN | WARN |
| opamp_noninverting | tessera-24-modular | in_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24-modular | out_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24-modular | gain | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24-modular | hf_in_pp | -0.47 | 0.30 | -0.39 / -0.54 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24-modular | hf_out_pp | +1.46 | 0.80 | +1.68 / +1.27 | yes | PASS | INCONCLUSIVE | PASS |
| opamp_noninverting | tessera-24-modular | gain_at_bw | +1.95 | 1.05 | +2.08 / +1.82 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| opamp_noninverting | tessera-24-a4 | in_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24-a4 | out_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24-a4 | gain | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24-a4 | hf_in_pp | -0.40 | 0.27 | -0.33 / -0.46 | yes | PASS | PASS | PASS |
| opamp_noninverting | tessera-24-a4 | hf_out_pp | +1.57 | 0.85 | +1.77 / +1.41 | yes | PASS | INCONCLUSIVE | PASS |
| opamp_noninverting | tessera-24-a4 | gain_at_bw | +1.97 | 1.06 | +2.10 / +1.87 | yes | PASS | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| sallen_key_lp | tessera-24-modular | in_pp | -0.26 | 0.21 | -0.26 / -0.26 | yes | PASS | PASS | PASS |
| sallen_key_lp | tessera-24-modular | out_pp | -3.90 | 2.09 | -3.12 / -4.48 | yes | WARN | INCONCLUSIVE | WARN |
| sallen_key_lp | tessera-24-modular | gain | -3.66 | 1.96 | -2.87 / -4.24 | yes | WARN | INCONCLUSIVE | WARN |
| sallen_key_lp | tessera-24-modular | tdelay | +1.06 | 0.59 | +0.89 / +1.18 | yes | PASS | PASS | PASS |
| sallen_key_lp | tessera-24-modular | phase_deg | -1.06 | 0.59 | -0.89 / -1.18 | yes | PASS | PASS | PASS |
| sallen_key_lp | tessera-24-a4 | in_pp | -0.26 | 0.21 | -0.26 / -0.26 | yes | PASS | PASS | PASS |
| sallen_key_lp | tessera-24-a4 | out_pp | -3.90 | 2.09 | -3.12 / -4.48 | yes | WARN | INCONCLUSIVE | WARN |
| sallen_key_lp | tessera-24-a4 | gain | -3.66 | 1.96 | -2.87 / -4.24 | yes | WARN | INCONCLUSIVE | WARN |
| sallen_key_lp | tessera-24-a4 | tdelay | +1.06 | 0.59 | +0.89 / +1.18 | yes | PASS | PASS | PASS |
| sallen_key_lp | tessera-24-a4 | phase_deg | -1.05 | 0.59 | -0.89 / -1.18 | yes | PASS | PASS | PASS |
| filter_chain | tessera-24-modular | out_avg | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| filter_chain | tessera-24-modular | out_pp | -9.32 | 4.97 | -7.94 / -10.33 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| filter_chain | tessera-24-modular | in_pp | -0.25 | 0.21 | -0.25 / -0.25 | yes | PASS | PASS | PASS |
| filter_chain | tessera-24-modular | gain_f0 | -9.09 | 4.85 | -7.71 / -10.11 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| filter_chain | tessera-24-modular | s2_pp | -9.93 | 5.30 | -8.37 / -11.08 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| filter_chain | tessera-24-a4 | out_avg | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| filter_chain | tessera-24-a4 | out_pp | -9.05 | 4.83 | -7.67 / -10.07 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| filter_chain | tessera-24-a4 | in_pp | -0.25 | 0.21 | -0.25 / -0.25 | yes | PASS | PASS | PASS |
| filter_chain | tessera-24-a4 | gain_f0 | -8.82 | 4.70 | -7.44 / -9.84 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| filter_chain | tessera-24-a4 | s2_pp | -9.67 | 5.16 | -8.10 / -10.82 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| ina_3opamp | tessera-24-modular | dp_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-modular | dout_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-modular | gain | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-modular | cm_in_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-modular | cm_out_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-modular | cmrr_db | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-a4 | dp_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-a4 | dout_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-a4 | gain | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-a4 | cm_in_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-a4 | cm_out_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| ina_3opamp | tessera-24-a4 | cmrr_db | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| diode_clipper | tessera-24-modular | vmax | -1.19 | 0.66 | -0.95 / -1.37 | yes | PASS | PASS | PASS |
| diode_clipper | tessera-24-modular | vmin | +1.19 | 0.66 | +0.95 / +1.37 | yes | PASS | PASS | PASS |
| diode_clipper | tessera-24-a4 | vmax | -1.19 | 0.66 | -0.94 / -1.37 | yes | PASS | PASS | PASS |
| diode_clipper | tessera-24-a4 | vmin | +1.19 | 0.66 | +0.94 / +1.37 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24-modular | vc | -0.62 | 0.37 | -0.43 / -0.76 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24-modular | ve | -1.00 | 0.56 | -0.70 / -1.23 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24-modular | ic | +2.28 | 1.23 | +1.58 / +2.80 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| bjt_ce_bias | tessera-24-modular | out_pp | -68.56 | 36.54 | -61.05 / -72.33 | yes | FAIL | FAIL | FAIL |
| bjt_ce_bias | tessera-24-modular | in_pp | -0.85 | 0.48 | -0.90 / -0.83 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24-modular | gain | +68.29 | 36.39 | +60.69 / +72.10 | yes | FAIL | FAIL | FAIL |
| bjt_ce_bias | tessera-24-a4 | vc | -0.62 | 0.37 | -0.43 / -0.76 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24-a4 | ve | -1.00 | 0.56 | -0.70 / -1.23 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24-a4 | ic | +2.28 | 1.23 | +1.58 / +2.80 | yes | WARN | INCONCLUSIVE | INCONCLUSIVE (PASS–WARN) |
| bjt_ce_bias | tessera-24-a4 | out_pp | -68.56 | 36.54 | -61.05 / -72.33 | yes | FAIL | FAIL | FAIL |
| bjt_ce_bias | tessera-24-a4 | in_pp | -0.85 | 0.48 | -0.90 / -0.83 | yes | PASS | PASS | PASS |
| bjt_ce_bias | tessera-24-a4 | gain | +68.29 | 36.39 | +60.69 / +72.10 | yes | FAIL | FAIL | FAIL |
| ne555_astable | tessera-24-modular | period | +0.03 | 0.16 | +0.34 / -0.31 | no | PASS | PASS | PASS |
| ne555_astable | tessera-24-modular | freq | -0.03 | 0.16 | -0.34 / +0.31 | no | PASS | PASS | PASS |
| ne555_astable | tessera-24-modular | thigh | +0.26 | 0.21 | +0.52 / +0.00 | no | PASS | PASS | PASS |
| ne555_astable | tessera-24-modular | duty | +0.23 | 0.21 | +0.18 / +0.31 | yes | PASS | PASS | PASS |
| ne555_astable | tessera-24-a4 | period | +0.03 | 0.16 | +0.34 / -0.31 | no | PASS | PASS | PASS |
| ne555_astable | tessera-24-a4 | freq | -0.03 | 0.16 | -0.34 / +0.31 | no | PASS | PASS | PASS |
| ne555_astable | tessera-24-a4 | thigh | +0.26 | 0.21 | +0.52 / +0.00 | no | PASS | PASS | PASS |
| ne555_astable | tessera-24-a4 | duty | +0.23 | 0.21 | +0.18 / +0.31 | yes | PASS | PASS | PASS |
| counter4 | tessera-24-modular | p0 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24-modular | f0 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24-modular | p3 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24-modular | f3 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24-a4 | p0 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24-a4 | f0 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24-a4 | p3 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| counter4 | tessera-24-a4 | f3 | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| pwm_rc_ripple | tessera-24-modular | vavg | -0.00 | 0.16 | -0.00 / -0.00 | yes | PASS | PASS | PASS |
| pwm_rc_ripple | tessera-24-modular | ripple_pp | +48.04 | 25.60 | +33.30 / +58.94 | yes | FAIL | FAIL | FAIL |
| pwm_rc_ripple | tessera-24-a4 | vavg | -0.00 | 0.16 | -0.00 / -0.00 | yes | PASS | PASS | PASS |
| pwm_rc_ripple | tessera-24-a4 | ripple_pp | +48.04 | 25.61 | +33.31 / +58.95 | yes | FAIL | FAIL | FAIL |
| pwm_rc_ripple_1k | tessera-24-modular | vavg | -0.01 | 0.16 | -0.01 / -0.01 | yes | PASS | PASS | PASS |
| pwm_rc_ripple_1k | tessera-24-modular | ripple_pp | +382.17 | 203.67 | +280.15 / +451.03 | yes | FAIL | FAIL | FAIL |
| pwm_rc_ripple_1k | tessera-24-a4 | vavg | -0.01 | 0.16 | -0.01 / -0.01 | yes | PASS | PASS | PASS |
| pwm_rc_ripple_1k | tessera-24-a4 | ripple_pp | +382.18 | 203.68 | +280.16 / +451.04 | yes | FAIL | FAIL | FAIL |
| pulsed_load_bank | tessera-24-modular | vavg | -65.03 | 34.66 | -43.82 / -81.17 | yes | FAIL | FAIL | FAIL |
| pulsed_load_bank | tessera-24-modular | ripple_pp | +70895.45 | 37782.93 | +49920.12 / +86427.14 | yes | FAIL | FAIL | FAIL |
| pulsed_load_bank | tessera-24-a4 | vavg | -65.02 | 34.65 | -43.81 / -81.16 | yes | FAIL | FAIL | FAIL |
| pulsed_load_bank | tessera-24-a4 | ripple_pp | +70883.87 | 37776.76 | +49911.58 / +86420.73 | yes | FAIL | FAIL | FAIL |
| buck_esr_ripple | tessera-24-modular | — | | | | | | | does not fit |
| buck_esr_ripple | tessera-24-a4 | — | | | | | | | does not fit |
| boost_openloop | tessera-24-modular | vout | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | tessera-24-modular | ripple_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | tessera-24-modular | il_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | tessera-24-a4 | vout | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | tessera-24-a4 | ripple_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| boost_openloop | tessera-24-a4 | il_pp | +0.00 | 0.16 | +0.00 / +0.00 | yes | PASS | PASS | PASS |
| opamp_slew | tessera-24-modular | t_slew | +0.65 | 0.38 | +0.45 / +0.80 | yes | PASS | PASS | PASS |
| opamp_slew | tessera-24-modular | slew_v_per_us | -0.64 | 0.38 | -0.44 / -0.80 | yes | PASS | PASS | PASS |
| opamp_slew | tessera-24-modular | t_rise | +12.96 | 6.91 | +4.71 / +19.23 | no | FAIL | INCONCLUSIVE | INCONCLUSIVE (WARN–FAIL) |
| opamp_slew | tessera-24-a4 | t_slew | +0.65 | 0.38 | +0.45 / +0.80 | yes | PASS | PASS | PASS |
| opamp_slew | tessera-24-a4 | slew_v_per_us | -0.64 | 0.38 | -0.44 / -0.80 | yes | PASS | PASS | PASS |
| opamp_slew | tessera-24-a4 | t_rise | +8.28 | 4.42 | +0.73 / +14.00 | no | WARN | INCONCLUSIVE | INCONCLUSIVE (PASS–FAIL) |
| schmitt_trigger | tessera-24-modular | vth_hi | +0.05 | 0.17 | +0.04 / +0.06 | yes | PASS | PASS | PASS |
| schmitt_trigger | tessera-24-modular | vth_lo | -0.07 | 0.17 | -0.06 / -0.08 | yes | PASS | PASS | PASS |
| schmitt_trigger | tessera-24-modular | hyst | +0.64 | 0.38 | +0.54 / +0.75 | yes | PASS | PASS | PASS |
| schmitt_trigger | tessera-24-a4 | vth_hi | +0.05 | 0.17 | +0.04 / +0.06 | yes | PASS | PASS | PASS |
| schmitt_trigger | tessera-24-a4 | vth_lo | -0.07 | 0.17 | -0.06 / -0.08 | yes | PASS | PASS | PASS |
| schmitt_trigger | tessera-24-a4 | hyst | +0.64 | 0.38 | +0.55 / +0.75 | yes | PASS | PASS | PASS |
