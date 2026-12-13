# Golden-reference circuit benchmark (Studio audit, December 2026)

Part of the holistic Studio audit (`docs/audit/2026-12/`). Question asked: **when Studio imports a
circuit whose answer we already know, does it get that answer, and when it does not, why?**

*Extended 2026-12-13 with seven switching-ripple and dynamic circuits and a stress layer:
see [ripple-stress.md](ripple-stress.md). The tables below are the original 16 circuits.*

## Summary

1. Plain ngspice matches the hand calculation on 14 of 16 golden circuits to within 0.1-1 %
   (5 % for the textbook BJT bias). The one real gap is the repo's **TPS5430 macro**, which
   regulates by pulse skipping: about 7x the output ripple of the real part's fixed-frequency PWM (G-7).
2. On the board, Studio is accurate wherever a circuit's low-impedance parts sit inside a
   project-tile loop or are high-impedance: divider 0.4 %, non-inverting gain 0.0 %, INA gain and
   CMRR exact, 555 within 0.8 %, counter exact, 10 k RC within 1.8 %.
3. It is **not** accurate when low-impedance parts sit outside a loop and reach each other through
   the matrix: 1 k RC gain -11 %, high-pass phase -17 %, series RLC Q 10 -> 1.6, inverting gain -11.5 %,
   CE-stage gain -70 %. The attribution runs show that **switch/path resistance** causes almost all
   of this; pin and bus capacitance add 1-2 %. That is real board physics, not a twin bug. The gap
   is that ADR-003's loop-local rule does not cover these parts (G-4).
4. Six product bugs or disclosure gaps were found. A third AWG source is silently wired ideally (G-1).
   A 1 A load is routed through CH446Q signal switches and ERC passes (G-2). Blank parts are simulated
   but not wired, and no verdict says so (G-3). The per-Sub-CCT Δ audit hides compounded error (G-5).
   Recombine drops `i()` measurements (G-6). On the A4 profile one buck run is 13x slower (G-10).
5. All four board profiles agree with each other within about 2 % on every circuit, so the
   24-bay build choice (modular vs A4) does not change any of these conclusions.

## What was built

| Path | What it is |
|---|---|
| `virtual-bench/tests/fixtures/golden/*.cir` | 16 golden decks, each with its hand calculation in the header comment |
| `virtual-bench/tests/fixtures/golden/golden_models.lib` | OPA172 macro (copied from the dual-fan deck), 1N4148, 2N3904 |
| `virtual-bench/tests/golden_circuits.py` | Hand calculations in code, the Studio runner, the error-attribution tool |
| `virtual-bench/tests/test_golden_circuits.py` | pytest: hand vs ngspice, hand vs Studio board, bugs as strict xfails |
| `virtual-bench/tests/conftest.py` | `--run-slow` option and `slow` marker (also `TESSERA_RUN_SLOW=1`) |
| `virtual-bench/scripts/golden_report.py` | Regenerates every table in this document |
| `docs/audit/2026-12/golden-circuits-results.json` | Raw results of the run below |

Run it:

```
cd virtual-bench
pytest tests/test_golden_circuits.py              # ~20 s: ngspice vs hand + Rev-1 board for the quick circuits
pytest tests/test_golden_circuits.py --run-slow   # all 4 profiles + converters, ~17 min (the A4 buck is most of it, G-10)
python scripts/golden_report.py --json r.json --markdown r.md
```

The default run fits the existing `virtual-bench-tests` CI job with no workflow change. Known gaps
are `xfail(strict=True)` and carry their finding ID. When someone fixes one, its test XPASSes and
fails, so the fix also has to update the suite's expectations. This works like a vendor's
"known failures" list.

No product code was changed.

## Method

**Circuits.** Each circuit was chosen because its answer comes from a formula, not a simulator. Every
deck uses `.tran` with `.meas`, because that is the only analysis the Sub-CCT path replays across
cuts. Frequency-domain properties are measured by driving one sine at the frequency of interest:
amplitude ratio and zero-crossing delay give gain and phase at fc/f0. Bandwidth is measured by driving
a second copy of the stage at the predicted -3 dB frequency.

| Circuit | Stresses | Hand result |
|---|---|---|
| `rc_lowpass` / `rc_lowpass_10k` | passive, impedance level 1 k vs 10 k | fc = 1 kHz, 1/sqrt(2), -45 deg |
| `rc_highpass` | passive, shunt R to ground | fc = 1 kHz, +45 deg |
| `rlc_series` | low-impedance resonant loop, blank inductor | f0 = 5.03 kHz, Q = 10.0 |
| `divider_loaded` | DC, SMU source | 1.6667 V |
| `opamp_inverting` | op-amp tile, summing node | gain -10, BW 909 kHz |
| `opamp_noninverting` | op-amp tile | gain 11, BW 909 kHz |
| `sallen_key_lp` | active filter, R/C outside the loop | Butterworth f0 = 1.125 kHz, Q = 0.707 |
| `filter_chain` | four op-amp loops: forces a **split** on Rev-1 (3 Sub-CCTs) | H(0) = -2, \|H(f0)\| = 1.414 |
| `ina_3opamp` | INA gain and CMRR with a 0.1 % resistor mismatch, three AWG sources | G = 10.09, CMRR = 86.1 dB |
| `diode_clipper` | blank discrete diodes | clip at 0.653 V (Shockley + RS) |
| `bjt_ce_bias` | blank BJT, bias network, bypass cap | IC = 0.50 mA, VC = 3.89 V, gain -34.8 |
| `ne555_astable` | behavioural blank IC | f = 6.870 kHz, duty 52.4 % |
| `counter4` | XSPICE digital, blank digital IC | Q0 = 500 kHz, Q3 = 62.5 kHz |
| `buck_openloop` | textbook synchronous buck, switches simulation-only | 5.000 V, dI = 0.663 A, dV = 8.81 mV |
| `buck_ripple` | TPS5430 tile + inductor tile (the Studio power path) | 4.994 V, dI = 0.85 A, dV ~ 24 mV |

**Studio path.** For each circuit and board profile (`rev1`, `tessera-24`, `tessera-24-modular`,
`tessera-24-a4`): `parse_spice_design` -> `map_design` -> `partition_design` (project tiles on, the
Studio default) -> `evaluate_partition` (whole design, each Sub-CCT isolated and on the matrix) ->
`recombine` in matrix mode. The **board value** is the recombined matrix-mode `.meas`. Four circuits
were also run with project tiles off (`loop_local=False`) on tessera-24.

**Attribution.** For one-Sub-CCT designs, the generated matrix deck was run again with board effects
removed one at a time (test-side text edits, `strip_board`): the AWG 50 ohm taps, then every
resistor inside the `tessera_*` interconnect subcircuits (switch, pogo and lane resistance), then
every capacitor in them. Each removal's step is that effect's share of the error. Whatever is
left between the stripped deck and the ideal-mode deck is pipeline or model behaviour.

**Bands.** ngspice must match the hand value within each metric's stated tolerance (0.01-1 %;
2-10 % where the hand formula deliberately leaves out a model term). The board may add Studio's own
PASS band (2 %) on top of that.

## Results: hand vs ngspice vs Studio board

Δ % is against the **hand** value. t24 = tessera-24, t24-mod = three modules on a backplane,
t24-a4 = one A4 board.

| Circuit | Metric | Hand | ngspice | Δ ngspice % | rev1 | Δ % | t24 | Δ % | t24-mod | Δ % | t24-a4 | Δ % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| rc_lowpass | gain | 0.7071 | 0.7071 | -0.00 | 0.6267 | -11.38 | 0.6265 | -11.40 | 0.6267 | -11.38 | 0.6267 | -11.38 |
| rc_lowpass | phase_deg | -45 | -45 | +0.00 | -44.17 | +1.84 | -44.18 | +1.82 | -44.17 | +1.84 | -44.17 | +1.84 |
| rc_lowpass_10k | gain | 0.7071 | 0.7071 | -0.00 | 0.6957 | -1.61 | 0.6944 | -1.79 | 0.6959 | -1.59 | 0.6959 | -1.59 |
| rc_lowpass_10k | phase_deg | -45 | -45 | +0.00 | -45.18 | -0.40 | -45.28 | -0.62 | -45.17 | -0.37 | -45.17 | -0.37 |
| rc_highpass | gain | 0.7071 | 0.7071 | +0.00 | 0.7141 | +0.98 | 0.714 | +0.98 | 0.7141 | +0.99 | 0.7141 | +0.99 |
| rc_highpass | phase_deg | 45 | 45 | +0.00 | 37.48 | -16.71 | 37.47 | -16.73 | 37.48 | -16.71 | 37.48 | -16.71 |
| rlc_series | gain_r | 1 | 1 | -0.00 | 0.1543 | -84.57 | 0.1543 | -84.57 | 0.1542 | -84.58 | 0.1543 | -84.57 |
| rlc_series | q | 10 | 10 | -0.00 | 1.557 | -84.43 | 1.557 | -84.43 | 1.557 | -84.43 | 1.557 | -84.43 |
| divider_loaded | vout | 1.667 | 1.667 | +0.00 | 1.659 | -0.43 | 1.659 | -0.43 | 1.659 | -0.43 | 1.659 | -0.43 |
| divider_loaded | iload | -0.0003333 | -0.0003333 | +0.00 | -0.0003319 | +0.43 | -0.0003319 | +0.43 | -0.0003319 | +0.43 | -0.0003319 | +0.43 |
| opamp_inverting | gain | -10 | -10 | +0.00 | -8.849 | +11.51 | -8.849 | +11.51 | -8.849 | +11.51 | -8.849 | +11.51 |
| opamp_inverting | gain_at_bw | 0.7071 | 0.7026 | -0.64 | 0.6675 | -5.61 | 0.6737 | -4.73 | 0.6652 | -5.93 | 0.6653 | -5.91 |
| opamp_noninverting | gain | 11 | 11 | -0.00 | 11 | -0.00 | 11 | -0.00 | 11 | -0.00 | 11 | -0.00 |
| opamp_noninverting | gain_at_bw | 0.7071 | 0.7026 | -0.64 | 0.7147 | +1.08 | 0.7209 | +1.95 | 0.7111 | +0.57 | 0.7114 | +0.61 |
| sallen_key_lp | gain | 0.7071 | 0.7071 | -0.00 | 0.6805 | -3.76 | 0.6789 | -3.99 | 0.6822 | -3.53 | 0.6822 | -3.53 |
| sallen_key_lp | phase_deg | -90 | -90.01 | -0.01 | -90.75 | -0.83 | -90.84 | -0.94 | -90.66 | -0.73 | -90.66 | -0.73 |
| filter_chain | out_avg | -0.2 | -0.2 | -0.01 | -0.2 | +0.01 | -0.2 | -0.01 | -0.2 | -0.01 | -0.2 | -0.01 |
| filter_chain | gain_f0 | 1.414 | 1.414 | +0.01 | 1.3 | -8.05 | 1.292 | -8.66 | 1.286 | -9.08 | 1.29 | -8.82 |
| filter_chain | s2_pp | 0.7071 | 0.7072 | +0.01 | 0.6485 | -8.28 | 0.6399 | -9.50 | 0.6369 | -9.93 | 0.6388 | -9.66 |
| ina_3opamp | gain | 10.09 | 10.09 | +0.02 | 10.09 | +0.02 | 10.09 | +0.02 | 10.09 | +0.02 | 10.09 | +0.02 |
| ina_3opamp | cmrr_db | 86.1 | 86.11 | +0.00 | 86.11 | +0.00 | 86.11 | +0.00 | 86.11 | +0.00 | 86.11 | +0.00 |
| diode_clipper | vmax | 0.6529 | 0.6532 | +0.05 | 0.6454 | -1.14 | 0.6454 | -1.14 | 0.6454 | -1.14 | 0.6454 | -1.14 |
| diode_clipper | vmin | -0.6529 | -0.6532 | -0.05 | -0.6454 | +1.14 | -0.6454 | +1.14 | -0.6454 | +1.14 | -0.6454 | +1.14 |
| bjt_ce_bias | vc | 3.889 | 3.937 | +1.22 | does not fit |  | 3.953 | +1.64 | 3.953 | +1.64 | 3.953 | +1.64 |
| bjt_ce_bias | ic | 0.0005049 | 0.0004833 | -4.28 | does not fit |  | 0.0004759 | -5.75 | 0.0004759 | -5.75 | 0.0004759 | -5.75 |
| bjt_ce_bias | gain | -34.81 | -33.01 | +5.16 | does not fit |  | -10.34 | +70.29 | -10.34 | +70.30 | -10.34 | +70.29 |
| ne555_astable | freq | 6870 | 6796 | -1.08 | 6838 | -0.46 | 6817 | -0.77 | 6853 | -0.25 | 6853 | -0.25 |
| ne555_astable | duty | 0.5238 | 0.5183 | -1.04 | 0.5198 | -0.76 | 0.5198 | -0.77 | 0.5195 | -0.83 | 0.5195 | -0.83 |
| counter4 | f0 | 5e+05 | 5e+05 | +0.00 | 5e+05 | +0.00 | 5e+05 | +0.00 | 5e+05 | +0.00 | 5e+05 | +0.00 |
| counter4 | f3 | 6.25e+04 | 6.25e+04 | +0.00 | 6.25e+04 | +0.00 | 6.25e+04 | +0.00 | 6.25e+04 | +0.00 | 6.25e+04 | +0.00 |
| buck_openloop | vout | 5 | 4.999 | -0.02 | 4.986 | -0.29 | 4.986 | -0.29 | 4.986 | -0.29 | 4.986 | -0.29 |
| buck_openloop | il_pp | 0.6629 | 0.6632 | +0.05 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| buck_openloop | ripple_pp | 0.008815 | 0.008846 | +0.35 | 3.612 | +40872.47 | 3.612 | +40872.54 | 3.612 | +40872.48 | 3.612 | +40872.48 |
| buck_ripple | vout | 4.994 | 4.921 | -1.45 | 4.897 | -1.93 | 4.905 | -1.78 | 4.902 | -1.84 | 4.9 | -1.88 |
| buck_ripple | il_pp | 0.8524 | 1.922 | +125.44 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| buck_ripple | ripple_pp | 0.02362 | 0.17 | +619.88 | 0.1876 | +694.20 | 0.1724 | +630.02 | 0.1786 | +656.17 | 0.1775 | +651.35 |

## Where the board error comes from

Rev-1. Each column after "Board" removes one more effect. The % columns are each step's share of
the error, as a % of the hand value.

| Circuit | Profile | Metric | Board | − AWG 50 Ω | − switch R | − pin/bus C | Ideal deck | AWG % | Switch R % | C % | Rest % |
|---|---|---|---|---|---|---|---|---|---|---|---|
| rc_lowpass | rev1 | gain | 0.6267 | 0.6267 | 0.7069 | 0.7071 | 0.7071 | +0.00 | -11.34 | -0.03 | -0.00 |
| rc_lowpass | rev1 | phase_deg | -44.17 | -44.17 | -45.02 | -45 | -45 | +0.00 | +1.88 | -0.04 | +0.00 |
| rc_lowpass_10k | rev1 | gain | 0.6957 | 0.6957 | 0.7048 | 0.7071 | 0.7071 | +0.00 | -1.28 | -0.33 | +0.00 |
| rc_lowpass_10k | rev1 | phase_deg | -45.18 | -45.18 | -45.19 | -45 | -45 | +0.00 | +0.02 | -0.42 | +0.00 |
| rc_highpass | rev1 | gain | 0.7141 | 0.7141 | 0.7069 | 0.7071 | 0.7071 | +0.00 | +1.01 | -0.03 | +0.00 |
| rc_highpass | rev1 | phase_deg | 37.48 | 37.48 | 44.98 | 45 | 45 | +0.00 | -16.68 | -0.04 | -0.00 |
| rlc_series | rev1 | gain_r | 0.1543 | 0.1543 | 0.9999 | 0.9999 | 1 | +0.00 | -84.56 | +0.00 | -0.01 |
| rlc_series | rev1 | q | 1.557 | 1.557 | 10 | 10 | 10 | +0.00 | -84.42 | +0.00 | -0.01 |
| divider_loaded | rev1 | vout | 1.659 | 1.659 | 1.667 | 1.667 | 1.667 | +0.00 | -0.43 | +0.00 | -0.00 |
| divider_loaded | rev1 | iload | -0.0003319 | -0.0003319 | -0.0003333 | -0.0003333 | -0.0003333 | +0.00 | +0.43 | +0.00 | +0.00 |
| opamp_inverting | rev1 | gain | -8.849 | -8.849 | -10 | -10 | -10 | +0.00 | +11.51 | +0.00 | +0.00 |
| opamp_inverting | rev1 | gain_at_bw | 0.6675 | 0.6677 | 0.7154 | 0.7026 | 0.7026 | -0.03 | -6.75 | +1.81 | +0.00 |
| opamp_noninverting | rev1 | gain | 11 | 11 | 11 | 11 | 11 | +0.00 | +0.00 | +0.00 | +0.00 |
| opamp_noninverting | rev1 | gain_at_bw | 0.7147 | 0.7147 | 0.7155 | 0.7026 | 0.7026 | +0.01 | -0.11 | +1.82 | +0.00 |
| sallen_key_lp | rev1 | gain | 0.6805 | 0.6805 | 0.7 | 0.7071 | 0.7071 | +0.00 | -2.76 | -1.00 | -0.00 |
| sallen_key_lp | rev1 | phase_deg | -90.75 | -90.75 | -90.42 | -90.01 | -90.01 | +0.00 | -0.36 | -0.45 | +0.00 |
| ina_3opamp | rev1 | gain | 10.09 | 10.09 | 10.09 | 10.09 | 10.09 | +0.00 | +0.00 | +0.00 | +0.00 |
| ina_3opamp | rev1 | cmrr_db | 86.11 | 86.11 | 86.11 | 86.11 | 86.11 | +0.00 | +0.00 | +0.00 | +0.00 |
| diode_clipper | rev1 | vmax | 0.6454 | 0.6475 | 0.6532 | 0.6532 | 0.6532 | -0.31 | -0.88 | +0.00 | -0.00 |
| diode_clipper | rev1 | vmin | -0.6454 | -0.6475 | -0.6532 | -0.6532 | -0.6532 | +0.31 | +0.88 | +0.00 | +0.00 |
| ne555_astable | rev1 | freq | 6838 | 6838 | 6723 | 6796 | 6796 | +0.00 | +1.69 | -1.06 | +0.00 |
| ne555_astable | rev1 | duty | 0.5198 | 0.5198 | 0.5181 | 0.5183 | 0.5183 | +0.00 | +0.32 | -0.04 | +0.00 |
| counter4 | rev1 | f0 | 5e+05 | 5e+05 | 5e+05 | 5e+05 | 5e+05 | +0.00 | +0.00 | +0.00 | +0.00 |
| counter4 | rev1 | f3 | 6.25e+04 | 6.25e+04 | 6.25e+04 | 6.25e+04 | 6.25e+04 | +0.00 | +0.00 | +0.00 | +0.00 |
| buck_openloop | rev1 | vout | 4.986 | 4.986 | 4.999 | 4.999 | 4.999 | +0.00 | -0.26 | +0.00 | +0.00 |
| buck_openloop | rev1 | il_pp | 5.909 | 5.909 | 0.6632 | 0.6632 | 0.6632 | +0.00 | +791.37 | +0.00 | +0.00 |
| buck_openloop | rev1 | ripple_pp | 3.612 | 3.612 | 0.008846 | 0.008846 | 0.008846 | +0.00 | +40872.12 | -0.00 | +0.00 |
| buck_ripple | rev1 | vout | 4.897 | 4.897 | 4.921 | 4.922 | 4.921 | +0.00 | -0.47 | -0.03 | +0.02 |
| buck_ripple | rev1 | il_pp | 1.878 | 1.878 | 1.968 | 1.962 | 1.922 | +0.00 | -10.46 | +0.71 | +4.69 |
| buck_ripple | rev1 | ripple_pp | 0.1876 | 0.1876 | 0.1681 | 0.1627 | 0.17 | +0.00 | +82.47 | +23.02 | -31.17 |

Reading it:

* **Switch/path resistance is the dominant term everywhere it matters.** A CH446Q hop is 65 ohm. A
  typical net is two hops (130 ohm), and the ground return through an RC bank adds about 22 ohm per
  branch. In a 1 k RC that is 26 % of R, and in a 31.6 ohm RLC loop it is about 5x R.
* **Capacitance** matters only at the high end: about 1.8 % of the 909 kHz op-amp bandwidth reading,
  1 % of the Sallen-Key gain, and 1 % of the 555 frequency (the timing cap's node).
* **AWG source impedance** does not move these metrics, because every deck measures its input at
  the board side of the tap. It does lower the stimulus (`in_pp` -2.4 % into 1 k, -20 % into the RLC).
* **Rest ~ 0** for everything except `buck_ripple`, where Studio's ideal-mode deck swaps the load for
  the E-load model and the absorbed carrier parts. That shows up as -31 % ripple and +4.7 % IL pp.
  This is expected: the matrix-vs-ideal comparison is the meaningful one for the converter.

## Project tiles on vs off (tessera-24)

| Circuit | Metric | Hand | Board, loops on project tiles | Δ % | Board, loops through matrix | Δ % |
|---|---|---|---|---|---|---|
| opamp_inverting | gain | -10 | -8.849 | +11.51 | -9.022 | +9.78 |
| opamp_inverting | gain_at_bw | 0.7071 | 0.6737 | -4.73 | 1.241 | +75.48 |
| opamp_noninverting | gain | 11 | 11 | -0.00 | 11.2 | +1.83 |
| opamp_noninverting | gain_at_bw | 0.7071 | 0.7209 | +1.95 | 1.619 | +128.95 |
| sallen_key_lp | gain | 0.7071 | 0.6789 | -3.99 | 0.6789 | -3.99 |
| sallen_key_lp | phase_deg | -90 | -90.84 | -0.94 | -90.84 | -0.94 |
| ina_3opamp | gain | 10.09 | 10.09 | +0.02 | 361 | +3477.68 |
| ina_3opamp | cmrr_db | 86.1 | 86.11 | +0.00 | 40.04 | -53.50 |

This confirms ADR-003 independently. With the loops routed through the matrix, the three-op-amp INA
oscillates: about 7 V pp at the output, "gain" 361, CMRR 40 dB. This is the same failure as the
dual-fan INA before PR 71. The single op-amp stages peak by 75-130 % at their bandwidth frequency.
With project tiles on, all of this goes away. The Sallen-Key result does not change, because its
unity-gain loop is local either way and its R/C network sits outside the loop in both cases.

## Findings

Severity: **High** = can give a wrong answer with a PASS, or puts hardware at risk. **Medium** =
wrong or misleading output that a careful user would catch. **Low** = friction.

### G-1 (High, bug) Instrument over-subscription is silent

`ina_3opamp` has three AWG sources (two differential inputs plus the common-mode input). Rev-1,
`tessera-24-modular` and `tessera-24-a4` have two AWG channels. On those profiles the third source
(`VCM`) is wired **ideally**, straight to the project tile with no switch, tap or lane. Yet the
partition is `feasible`, ERC passes, `issues` is empty, and the evaluation verdict is PASS. The only
trace is a placement `sim_link` whose reason is wrong for this case: *"only one bench endpoint (the
rest is simulation-only or a blank tile)"*. On `tessera-24`, which has 6 AWGs, the same net is routed
(`X_CM A5_P3 AWG3`). Evidence: `test_instrument_oversubscription_is_reported` (strict xfail).
**Suggestion:** count instrument channels per kind in the placer. When a source cannot get one,
raise a partition issue ("3 AWG sources, board has 2"). Either make it infeasible or mark the net
SIM-ONLY with that reason, and show it in the Δ-audit notes.

### G-2 (High, safety) A 1 A load net goes through CH446Q signal switches, and ERC passes

`buck_openloop` builds its converter from simulation-only `S` switches, so map_design never sees a
power stage. The 5 ohm load and the 47 uF output cap are classed PASSIVE/ANALOG. Net `out` is
routed as `ANALOG_SIGNAL` over ABUS0 (pogo + CH446Q, 130 ohm), and ERC reports
`{"passed": true, "errors": [], "warnings": []}`. The whole-design simulation already shows 1 A in
that load. On the board model, the ripple is 3.6 V instead of 8.8 mV and the inductor current is
5.9 A pp instead of 0.66 A. On real hardware it would be a switch over its current rating. The
TPS5430 version of the same converter is handled correctly: its load becomes an E-load and its net
a power net. Evidence: `test_power_net_through_signal_switches_is_refused` (strict xfail).
**Suggestion:** ERC should check each routed net's simulated RMS/peak current (Studio already runs
the whole design first) against the switch class rating. Net-class inference should also treat a
net that carries more than ~50 mA in simulation as a power net. Both belong with the safety thread's
findings.

### G-3 (Medium, disclosure) Blank parts are simulated but not wired, and no verdict says so

Diodes, BJTs, the 555, the counter, and any inductor other than 10 uH become BLANK. The placer
reserves a bay and records *"simulated with its model, not wired on the bench"* in `sim_links`, then
connects the part's pins ideally in the matrix deck. The Δ-audit and recombine verdicts carry no
note. So `ne555_astable`, `counter4` and `diode_clipper` PASS partly because their active part never
touches a switch. In `rlc_series` the series loop L-C is also ideal, so the real Q collapse would
be even worse. **Suggestion:** copy `sim_links` into the evaluation notes, and tag each row whose
.meas reads a net touched by a blank part as "partly simulated". The design report should list them
too.

### G-4 (High, accuracy, by design but under-ruled) Low-impedance parts outside loops lose 4-85 %

See the attribution table. ADR-003's loop-local rule keeps *feedback loops* on a project tile.
Several equally sensitive structures are not loops and still go through the matrix:

| Structure | Example | Effect |
|---|---|---|
| Resistor into a virtual-ground summing node | `opamp_inverting` Rin | gain -11.5 % (Rin + 130 ohm) |
| Emitter/source bypass capacitor | `bjt_ce_bias` CE | gain -35 -> -10 (130 ohm unbypassed) |
| Series resonant loop | `rlc_series` | Q 10 -> 1.6 |
| Low-R passive network | `rc_lowpass` 1 k, `rc_highpass` | -11 % gain, -17 % phase |
| Filter R/C around a unity-gain buffer | `sallen_key_lp`, `filter_chain` | -4 % per stage, -8 to -10 % for 4th order |

**Suggestion:** (a) Pull these into the loop-local rule: the summing-node resistor, bypass caps to a
transistor's emitter or source, and series L-C loops. (b) Add a general import/ERC warning when a
routed path's resistance exceeds about 1 % of the impedance it is in series with (the R value, or
1/(2 pi f C) at the analysis frequency). For example: "R1 = 1 k sees 260 ohm of switches: expect
about -11 % at fc. Place R1 and C1 on one passive tile or scale to 10 k." The `rc_lowpass_10k` row
shows the scale-up fix (-11.4 % -> -1.6 %).

### G-5 (Medium, UX/semantics) The per-Sub-CCT Δ audit understates compounded error

`filter_chain` on Rev-1 splits into 3 Sub-CCTs. The Δ audit shows S1 PASS, S2 -6.3 % (WARN) and
S3 -0.01 % (PASS), because each Sub-CCT is replayed with the *ideal* whole-design waveform at its
cut. Recombined on the board, the output is -8.1 % (WARN). This is how ADR-002 defines the audit, but
a user reading "S3 PASS" will think the output is right. **Suggestion:** lead the Design tab with the
recombined verdict, and label per-Sub-CCT rows "error added by this Sub-CCT alone".

### G-6 (Medium, bug) Recombine drops `i()` measurements

`.meas tran il_pp PP i(L1)` is kept verbatim in the recombined deck. L1 now lives inside
`X_S1 ... tessera_subcct_s1`, so the measurement fails (n/a) in every recombined run of both bucks.
Node references are rewritten (`v(x_s2.out)`) but element currents are not: they need
`i(l.x_s1.l1)`. The per-Sub-CCT evaluation is not affected (`il_pp` matrix 1.878 A). Evidence:
`test_recombine_rewrites_current_measurements` (strict xfail).

### G-7 (Medium, model) The TPS5430 macro pulse-skips instead of running fixed-frequency PWM

The macro samples FB < reference at each clock and fires a fixed-duty pulse only when it is low. It
regulates, but in bursts. At 24 V -> 5 V, 1 A: Vout = 4.92 V (-1.5 % vs 4.994 V), IL ripple 1.92 A pp
(2.3x), output ripple 170 mV (about 7x the ~24 mV fixed-PWM estimate). The real TPS5430 is a 500 kHz
voltage-mode PWM controller. Any ripple or PSRR conclusion that uses this macro (dual-fan v5/v12,
#66) is about the macro, not the board. The board-vs-whole Δs stay valid. **Suggestion:** replace it
with an averaged or PWM voltage-mode macro (or TI's PSpice model if its license allows), and give the
tile a `model_fidelity` note.

### G-8 (Low, sim settings) Ripple needs a small max step, and Studio reuses the design's

`buck_openloop` at `.tran ... 20n` max step reads 9.24 mV ripple (+4.6 %). At 2 n it reads 8.85 mV
(+0.35 %). Studio reuses the imported deck's `.tran`, so a ripple measurement can be 5 % off before
the board is involved. **Suggestion:** when a deck has PULSE/switch sources, warn if TMAX is above
~1/100 of the shortest period.

### G-9 (Low) A one-transistor CE stage does not fit Rev-1, and the message calls it a feedback loop

`bjt_ce_bias` (9 passives + 1 blank BJT) is infeasible on Rev-1: "Feedback loop CIN, R1, R2, RC, RE,
CE, COUT, RL does not fit ... no free analog bay for a passive tile". It fits every 24-bay profile.
Not fitting is fair: 3 analog bays, and passive tiles hold 4 positions each. But the group is a bias
network, not a feedback loop. The partitioner's SCC grouping treats the BJT's base-emitter-collector
coupling as a loop. **Suggestion:** say "tightly coupled group" or name it after its anchor part.

### G-10 (Low, performance) One converter run on the A4 profile is 13x slower

`buck_ripple` takes about 83 s for eval + recombine + attribution on rev1, t24 and t24-mod, but
880 s on t24-a4, close to the 900 s timeout. Run alone, its A4 matrix deck takes 211 s (other profiles
~15 s). ngspice's timestep collapses at about t = 2.62 ms. In `spec.py` the A4 profile differs from the
modular one only in lane capacitance and module pitch, so the lane C values are the first suspect. **Suggestion:** look at the lane C values next to the converter's switch
node, or add `.options` defaults (e.g. `method=gear`) for decks with switching tiles. Worth a look
before an A4 user imports a converter.

### G-11 (Low, import) `.meas PP v(a,b)` fails silently in ngspice

ngspice cannot take PP/AVG of a differential vector in `.meas` ("no such vector as 'v(a,out)'"). The
measurement just comes back `failed`, and the stage-1 deck check (`analyse_deck`) gives no warning.
The golden decks work around it (single-ended nodes, symmetric drives). **Suggestion:** have the
deck check flag `.meas ... v(x,y)` and suggest a `B` source or a single-ended node.

## What held up

* **Cuts are clean.** Every isolated Sub-CCT matched the whole design within 0.02 % (worst
  `filter_chain` 0.012 %). Replay and the load fit are sound for these circuits.
* **Project tiles work.** INA gain and CMRR survive the board exactly, and non-inverting gain is 0.00 %.
  Compare the 361x INA failure with them off.
* **Profiles agree.** Every metric is within ~2 % across rev1, t24, t24-mod and t24-a4, so the
  modular-vs-A4 decision (ADR-004) does not hinge on analog accuracy at these frequencies.
* **The SPICE import handles real-world deck shapes:** `.include`, nested `.subckt`, XSPICE `A`
  devices, behavioural `B` sources, `.param`, and `PARAM=` measurements.

## Industry comparison: golden-reference regression in EDA

| Practice | How vendors / projects do it | Tessera now (with this PR) |
|---|---|---|
| Golden output files | Xyce keeps a large public regression suite of netlists. Each is compared to a stored "gold standard" output with per-test tolerances (`xyce_verify`); a test passes only within tolerance. [Xyce: Running the Regression Suite](https://xyce.sandia.gov/documentation/RunningTheTests.html), [Xyce_Regression repo](https://github.com/Xyce/Xyce_Regression) | Golden values come from **hand calculations**, not stored waveforms, so a simulator bug cannot become the reference. Tolerances are per metric. |
| Simulator self-regression | ngspice's `make check` reruns `tests/` decks and diffs their output against stored `.out` files. A separate "non regression" benchmark set tracks results across releases. [ngspice QA](https://ngspice.sourceforge.io/quality.html), [ngspice bench](https://ngspice.sourceforge.io/bench.html) | `test_ngspice_matches_hand` also catches a change in the installed ngspice version, because the reference is independent of it. |
| Spec-driven verification | Cadence Virtuoso ADE Verifier ties each simulation result to a written requirement with pass/fail limits and tracks coverage of the requirements. [ADE Verifier](https://www.cadence.com/ja_JP/home/resources/datasheets/virtuoso-ade-verifier-ds.html) | Each golden metric is a requirement with a limit. Known misses are strict xfails tagged with a finding ID: a lightweight requirements-traceability table. |
| Known-failure lists | Large regression farms keep waived or expected-failure lists so new breakage stands out. | `KNOWN_BOARD_GAPS` + `xfail(strict=True)`: a fix forces the list to be updated. |
| Model QA (foundry PDKs) | PDK model decks ship with small characterisation circuits and expected values (e.g. the open GF180MCU PDK's `models/ngspice/testing` and `models/xyce/testing`). | Same idea for tiles: `golden_models.lib` pins the OPA172 macro behaviour. G-7 shows the TPS5430 macro needs this. |

Where Tessera is still behind: no stored waveform goldens (only scalar `.meas`), no AC/noise goldens
(the Sub-CCT path is transient-only), no Monte-Carlo or corner runs, and no tolerance study for real
parts (1 % resistors would move the INA CMRR more than the board does). These are the next steps
below.

## Next steps (suggested, not done here)

1. Fix G-1, G-2 and G-6. Each has a strict-xfail test waiting.
2. Extend the loop-local rule and add the path-impedance warning (G-4). Then re-baseline
   `KNOWN_BOARD_GAPS`: the G-4 entries should XPASS.
3. Replace or annotate the TPS5430 macro (G-7) before more ripple work.
4. Add a nightly CI job that runs `--run-slow` (about 17 min) and uploads `golden_report.py` output as
   an artifact. The default per-PR run stays ~20 s.
5. Add AC goldens once the Sub-CCT path supports `.ac` replay, plus stored-waveform goldens for the
   dual-fan reference design.

## Appendix: pipeline notes per run

"Simulation-only links" counts the placer's `sim_links` (see G-1, G-3).

| Circuit | Profile | Sub-CCTs | Eval verdict | Recombine verdict | Worst cut Δ % (isolated) | Simulation-only links | Issues | Time s |
|---|---|---|---|---|---|---|---|---|
| rc_lowpass | rev1 | 1 | FAIL | FAIL | 0 | none | none | 1.6 |
| rc_lowpass | t24 | 1 | FAIL | FAIL | 0 | none | none | 1.7 |
| rc_lowpass | t24-mod | 1 | FAIL | FAIL | 0 | none | none | 1.6 |
| rc_lowpass | t24-a4 | 1 | FAIL | FAIL | 0 | none | none | 1.6 |
| rc_lowpass_10k | rev1 | 1 | PASS | PASS | 0 | none | none | 1.7 |
| rc_lowpass_10k | t24 | 1 | WARN | WARN | 0 | none | none | 1.8 |
| rc_lowpass_10k | t24-mod | 1 | PASS | PASS | 0 | none | none | 1.8 |
| rc_lowpass_10k | t24-a4 | 1 | PASS | PASS | 0 | none | none | 1.7 |
| rc_highpass | rev1 | 1 | FAIL | FAIL | 0 | none | none | 1.7 |
| rc_highpass | t24 | 1 | FAIL | FAIL | 0 | none | none | 1.9 |
| rc_highpass | t24-mod | 1 | FAIL | FAIL | 0 | none | none | 1.7 |
| rc_highpass | t24-a4 | 1 | FAIL | FAIL | 0 | none | none | 1.8 |
| rlc_series | rev1 | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; 2 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.5 |
| rlc_series | t24 | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; 2 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.4 |
| rlc_series | t24-mod | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; 2 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.3 |
| rlc_series | t24-a4 | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; 2 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.3 |
| divider_loaded | rev1 | 1 | PASS | PASS | 0 | none | none | 1.3 |
| divider_loaded | t24 | 1 | PASS | PASS | 0 | none | none | 1.4 |
| divider_loaded | t24-mod | 1 | PASS | PASS | 0 | none | none | 1.4 |
| divider_loaded | t24-a4 | 1 | PASS | PASS | 0 | none | none | 1.5 |
| opamp_inverting | rev1 | 1 | FAIL | FAIL | 0 | none | none | 20.1 |
| opamp_inverting | t24 | 1 | FAIL | FAIL | 0 | none | none | 20.3 |
| opamp_inverting | t24-mod | 1 | FAIL | FAIL | 0 | none | none | 19.8 |
| opamp_inverting | t24-a4 | 1 | FAIL | FAIL | 0 | none | none | 24.0 |
| opamp_inverting | t24 (no project tiles) | 1 | FAIL | FAIL | 0 | none | none | 23.5 |
| opamp_noninverting | rev1 | 1 | PASS | PASS | 0 | none | none | 19.5 |
| opamp_noninverting | t24 | 1 | WARN | WARN | 0 | none | none | 20.3 |
| opamp_noninverting | t24-mod | 1 | PASS | PASS | 0 | none | none | 19.7 |
| opamp_noninverting | t24-a4 | 1 | PASS | PASS | 0 | none | none | 19.6 |
| opamp_noninverting | t24 (no project tiles) | 1 | FAIL | FAIL | 0 | none | none | 20.7 |
| sallen_key_lp | rev1 | 1 | WARN | WARN | 0 | none | none | 3.0 |
| sallen_key_lp | t24 | 1 | WARN | WARN | 0 | none | none | 3.1 |
| sallen_key_lp | t24-mod | 1 | WARN | WARN | 0 | none | none | 3.1 |
| sallen_key_lp | t24-a4 | 1 | WARN | WARN | 0 | none | none | 3.3 |
| sallen_key_lp | t24 (no project tiles) | 1 | WARN | WARN | 0 | none | none | 3.0 |
| filter_chain | rev1 | 3 | WARN | WARN | 0.0122 | none | none | 3.0 |
| filter_chain | t24 | 1 | WARN | WARN | 0 | none | none | 4.3 |
| filter_chain | t24-mod | 1 | WARN | WARN | 0 | none | none | 4.3 |
| filter_chain | t24-a4 | 1 | WARN | WARN | 0 | none | none | 5.4 |
| ina_3opamp | rev1 | 1 | PASS | PASS | 0 | 1 net(s) with one bench endpoint | none | 2.4 |
| ina_3opamp | t24 | 1 | PASS | PASS | 0 | none | none | 2.2 |
| ina_3opamp | t24-mod | 1 | PASS | PASS | 0 | 1 net(s) with one bench endpoint | none | 2.2 |
| ina_3opamp | t24-a4 | 1 | PASS | PASS | 0 | 1 net(s) with one bench endpoint | none | 2.2 |
| ina_3opamp | t24 (no project tiles) | 2 | FAIL | FAIL | 0.000347 | none | none | 3.9 |
| diode_clipper | rev1 | 1 | PASS | PASS | 0 | 2 blank part(s) simulated, not wired; 1 net(s) with one bench endpoint; simulated with its model, not wired on the bench; simulated with its model, not wired on the bench | none | 1.5 |
| diode_clipper | t24 | 1 | PASS | PASS | 0 | 2 blank part(s) simulated, not wired; 1 net(s) with one bench endpoint; simulated with its model, not wired on the bench; simulated with its model, not wired on the bench | none | 1.6 |
| diode_clipper | t24-mod | 1 | PASS | PASS | 0 | 2 blank part(s) simulated, not wired; 1 net(s) with one bench endpoint; simulated with its model, not wired on the bench; simulated with its model, not wired on the bench | none | 1.6 |
| diode_clipper | t24-a4 | 1 | PASS | PASS | 0 | 2 blank part(s) simulated, not wired; 1 net(s) with one bench endpoint; simulated with its model, not wired on the bench; simulated with its model, not wired on the bench | none | 1.5 |
| bjt_ce_bias | rev1 | does not fit | N/A | N/A | n/a | 1 blank part(s) simulated, not wired; 2 net(s) with one bench endpoint; simulated with its model, not wired on the bench | Feedback loop CIN, R1, R2, RC, RE, CE, COUT, RL does not fit one rev1 board on its own: COUT: no free analog bay for a passive tile; RC: no free analog bay for a passive tile; S1 does not fit the rev1 | 0.0 |
| bjt_ce_bias | t24 | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; 1 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 3.0 |
| bjt_ce_bias | t24-mod | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; 1 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 3.0 |
| bjt_ce_bias | t24-a4 | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; 1 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 3.0 |
| ne555_astable | rev1 | 1 | PASS | PASS | 0 | 1 blank part(s) simulated, not wired; 3 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.8 |
| ne555_astable | t24 | 1 | PASS | PASS | 0 | 1 blank part(s) simulated, not wired; 3 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 3.0 |
| ne555_astable | t24-mod | 1 | PASS | PASS | 0 | 1 blank part(s) simulated, not wired; 3 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.9 |
| ne555_astable | t24-a4 | 1 | PASS | PASS | 0 | 1 blank part(s) simulated, not wired; 3 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.9 |
| counter4 | rev1 | 1 | PASS | PASS | 0 | 1 blank part(s) simulated, not wired; 6 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.8 |
| counter4 | t24 | 1 | PASS | PASS | 0 | 1 blank part(s) simulated, not wired; 6 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 3.0 |
| counter4 | t24-mod | 1 | PASS | PASS | 0 | 1 blank part(s) simulated, not wired; 6 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.8 |
| counter4 | t24-a4 | 1 | PASS | PASS | 0 | 1 blank part(s) simulated, not wired; 6 net(s) with one bench endpoint; simulated with its model, not wired on the bench | none | 2.9 |
| buck_openloop | rev1 | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; simulated with its model, not wired on the bench | none | 152.8 |
| buck_openloop | t24 | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; simulated with its model, not wired on the bench | none | 152.9 |
| buck_openloop | t24-mod | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; simulated with its model, not wired on the bench | none | 158.6 |
| buck_openloop | t24-a4 | 1 | FAIL | FAIL | 0 | 1 blank part(s) simulated, not wired; simulated with its model, not wired on the bench | none | 149.2 |
| buck_ripple | rev1 | 1 | FAIL | FAIL | 0 | 1 net(s) with one bench endpoint; S1: vin24: pins tied to the 24 V rail cannot be reached through the signal fabric (rail taps stop at 15 V) | none | 82.7 |
| buck_ripple | t24 | 1 | PASS | PASS | 0 | 1 net(s) with one bench endpoint; S1: vin24: pins tied to the 24 V rail cannot be reached through the signal fabric (rail taps stop at 15 V) | none | 83.3 |
| buck_ripple | t24-mod | 1 | WARN | WARN | 0 | 1 net(s) with one bench endpoint; S1: vin24: pins tied to the 24 V rail cannot be reached through the signal fabric (rail taps stop at 15 V) | none | 82.5 |
| buck_ripple | t24-a4 | 1 | WARN | WARN | 0 | 1 net(s) with one bench endpoint; S1: vin24: pins tied to the 24 V rail cannot be reached through the signal fabric (rail taps stop at 15 V) | none | 880.2 |
