# Ripple reproducers, more golden circuits and a stress layer (2026-12-13)

Follow-up to the [golden-reference benchmark](golden-circuits.md). Three questions:

1. Can the dual-fan 12 V ripple discrepancy (S2 `v12_pp`: -7 % on ngspice 42, +30 % on ngspice 47)
   be reproduced in something small enough to study?
2. Which other switching-ripple and dynamic behaviours have a known answer worth pinning?
3. How easily do Studio's answers move: other solver options, another ngspice version, large
   designs, many Sub-CCTs, long runs, wrong or extreme input?

Baseline: `main` at `3e4710e` (after PR 118). ngspice 47 built from source the way CI does it, and
ngspice 42 (Ubuntu 24.04 package). **No product code was changed**; everything here is fixtures,
tests, one report script and this write-up. Fragile behaviour is recorded as `xfail(strict=True)`
tests with a finding ID (RS-n), the same way the golden suite records G-n.

**Updated the same day, after [PR 120](https://github.com/spinnyballs/Tessera/pull/120) merged.**
PR 120 gave every sawtooth ramp in the demo and the fixtures an explicit pulse width and forbids a
literal `PW=0` in any deck in the repo. This PR was brought in line with it: the fan-spike
reproducer is now PR 120's `virtual-bench/tests/fixtures/fan_pwm_spike.cir` (same circuit, explicit
width), the as-found version with a zero-width ramp is generated at run time
(`fan_pwm_spike_pw0`), and the two buck reproducers use the corrected TPS5430 ramp. The dual-fan
table and reproducer 1 in section 1 are the as-found record from the baseline. Everything that
involves the fan spike, the buck pair or `buck_ripple` in section 3 was measured again on the merged
`main`. What the fix changed and what it left is in
[section 1, "After PR 120"](#after-pr-120-what-the-fix-changed).

## Summary

1. **The ripple discrepancy reproduces in a 0.5 s deck** (`fan_pwm_spike.cir`). At every PWM
   turn-on the fan driver's MOSFET charges the freewheel diode's capacitance: a supply-current spike
   a few nanoseconds wide. With the dual-fan solver options it is under-resolved, and how badly
   depends on the ngspice version: 0.08 A on 42, 0.41 A on 47, **0.536 A on both once reltol is
   tight**. The spike is replayed into S2 at the E-load node, 42 mΩ away from the 12 V capacitors, so
   it adds spike × 42 mΩ to the measured ripple on one version and almost nothing on the other. The
   buck stage, the board model and the whole-design reference do not move between versions (RS-1).
   The "Trace ngspice 47 vs 42 ripple difference" thread used this deck to pin the cause: ngspice 46
   changed what a `PULSE` with `PW=0` means, which the PWM ramp uses. PR 120 fixed the ramps: both
   versions now resolve the spike (0.536 and 0.547 A) and agree with each other. The spike still
   moves with the solver settings (0.29 to 0.62 A), and S2 `v12_pp` now reads FAIL on both versions
   because both see the spike.
2. **Part of the board's extra ripple is real and has a formula.** A chopped load behind path
   resistance adds `I_step × R_path` at the load: +8.4 mV (+15 %) for 0.2 A through 42 mΩ, the same
   on both ngspice versions (RS-2). A filter capacitor wired through crosspoints gets their
   resistance as ESR: a 10 k / 100 nF PWM filter reads **+64 %** ripple on every board, the 1 k / 1 µF
   version **+382 %** (RS-3). This is the mechanism behind the dual-fan `temp_*_pp` FAILs.
3. **Two new false accepts.** A circuit of passives and sources is ERC'd at a nominal 3.3 V and
   1 mA whatever its sources say: a 20 V source and a 0.2 A current-source load are routed through
   CH446Q signal switches and ERC passes (RS-4). A boost converter of which nothing is wired on the
   bench gets a plain PASS (RS-5).
4. **Solver settings are a hidden input.** The TPS5430 macro's ripple moves by several percent
   between ordinary settings, and one obvious "make it more accurate" setting (`reltol=1e-4` on the
   default method) stalls it on both ngspice versions (RS-7). Linear and well-conditioned circuits
   do not move (under 0.5 % across a 100× range of reltol and both integration methods).
5. **Sub-CCT audits do not add up.** A chain of eight gain-of-one stages splits into seven Sub-CCTs
   whose hand-on waveforms each pass within 0.6 %; the recombined board is 8.7 % low, 17.8 % with
   sixteen stages (RS-9). A `.meas` computed from values in two Sub-CCTs is a FAIL row in every
   Sub-CCT (RS-8).
6. **Scale.** Import and mapping are fast (10 000 parts in a quarter of a second). Partitioning is not: its
   placement trials grow with the square of the part count and its time with about the cube. 100
   dividers take 4 s, 200 take 38 s, 400 take minutes (RS-10).
7. **Input robustness.** No deck out of 38 wrong or extreme ones hung the importer or the runner, and
   every run ended in a result or a clean refusal. But 13 wrong decks import without a word (missing
   title line, duplicate names, negative or NaN values, no ground, circular parameters, recursive
   subcircuits), and one makes the importer raise a `RecursionError` (RS-13).
8. Cancel, timeouts, the output and memory caps and parallel runs all held.

## What was built

| Path | What it is |
|---|---|
| `virtual-bench/tests/fixtures/golden/` | 7 new golden decks: `pwm_rc_ripple`, `pwm_rc_ripple_1k`, `pulsed_load_bank`, `buck_esr_ripple`, `boost_openloop`, `opamp_slew`, `schmitt_trigger` |
| `virtual-bench/tests/fixtures/stress/` | 2 reproducer decks, each runnable with plain `ngspice -b`: `buck12_pwm_load`, `buck12_pwm_load_board`. The third reproducer, `fan_pwm_spike`, is `virtual-bench/tests/fixtures/fan_pwm_spike.cir`, shared with PR 120's `test_pulse_zero_width.py`; its zero-width variant `fan_pwm_spike_pw0` comes from `stress_harness.fan_spike_pw0()` |
| `virtual-bench/tests/golden_circuits.py` | hand calculations for the new circuits (exact PWM-RC ripple, ESR-dominated ripple) |
| `virtual-bench/tests/test_golden_circuits.py` | the new circuits in the three-way check; `BOARD_SHOULD_REFUSE` for false accepts |
| `virtual-bench/tests/stress_harness.py` | solver and version sweeps, design generators, 38 edge-case decks |
| `virtual-bench/tests/test_stress.py` | the stress tests |
| `virtual-bench/scripts/stress_report.py` | regenerates the tables below |
| `docs/audit/2026-12/ripple-stress-results.json` | raw results of the run below |

Run it:

```
cd virtual-bench
pytest tests/test_stress.py tests/test_golden_circuits.py        # default: about 1 min together
pytest tests/test_stress.py --run-slow                           # + converters, solver sweeps: about 4 min
TESSERA_NGSPICE_ALT=/usr/bin/ngspice pytest tests/test_stress.py --run-slow   # + the version matrix
python scripts/stress_report.py --json r.json --markdown r.md    # about half an hour, see --only and --quick
```

The default run adds about 25 s for `test_stress.py` and 15 s to the golden suite. Nothing in the
CI workflow changes. The version matrix only runs when `TESSERA_NGSPICE_ALT` points at a second
ngspice, so CI skips it; it is the check to run by hand before bumping the bundled ngspice.

## 1. Reproducing the 12 V ripple discrepancy

### The dual-fan numbers, both versions

`evaluate_partition` on the dual-fan demo, tessera-24, same code, two ngspice versions (about 10
minutes each). Rows that are not PASS on at least one version:

| Sub-CCT | .meas | whole 42 | board 42 | Δ % | verdict | whole 47 | board 47 | Δ % | verdict |
|---|---|---|---|---|---|---|---|---|---|
| S1 | v5_pp | 0.03191 | 0.03314 | +3.8 | WARN | 0.0301 | 0.03152 | +4.7 | WARN |
| S1 | avdd_pp | 0.0009961 | 0.0007967 | -20.0 | FAIL | 0.0009115 | 0.0009812 | +7.6 | WARN |
| S1 | ifan2_peak | 0.6352 | 0.7082 | +11.5 | FAIL | 0.7595 | 0.7628 | +0.4 | PASS |
| S2 | v12_pp | 0.0498 | 0.04635 | -6.9 | WARN | 0.04985 | 0.06471 | +29.8 | FAIL |
| S2 | temp_amp_pp_s1 | 0.001601 | 0.002316 | +44.6 | FAIL | 0.001606 | 0.002316 | +44.2 | FAIL |
| S2 | temp_amp_pp_s4 | 0.0001691 | 8.421e-05 | -50.2 | FAIL | 0.0001619 | 8.423e-05 | -48.0 | FAIL |
| S2 | temp_out_pp_s4 | 8.452e-06 | 0.0005194 | +6044.7 | FAIL | 8.584e-06 | 8.473e-05 | +887.2 | FAIL |
| S2 | duty2_s2 | 0.3994 | 0.4114 | +3.0 | WARN | 0.3991 | 0.4114 | +3.1 | WARN |
| S2 | duty2_s3 | 0.1602 | 0.1654 | +3.2 | WARN | 0.1598 | 0.1649 | +3.2 | WARN |

What this says before any reproducer:

* The **whole-design** `v12_pp` is the same on both versions (49.80 and 49.85 mV). Only the board
  value moves.
* Whole-design `ifan2_peak` already differs: 0.635 A on 42, 0.760 A on 47.
* Three verdicts flip with the ngspice version (`avdd_pp`, `ifan2_peak`, `v12_pp`), and
  `temp_out_pp_s4` reads 519 µV on one and 85 µV on the other. The verdict of a Sub-CCT is not yet
  independent of the simulator build.

The fan-2 supply current that the whole run hands to S2 (the `I_LD_v12` replay) peaks at **0.080 A
per PWM period on ngspice 42 and 0.556 A on ngspice 47** inside the 14 to 15 ms `v12_pp` window. On
the board that current enters at the E-load node, which the back-annotation puts 27 + 15 = 42 mΩ from
the output capacitors. In the whole design it lands directly on a 10 µF / 5 mΩ capacitor, which is why
the reference does not notice.

### Reproducer 1: `fan_pwm_spike_pw0` (0.5 s)

The dual-fan fan driver, fan and bulk capacitor on a stiff 12 V rail, PWM duty 0.4, 42 mΩ between
the capacitor and the fan feed, the dual-fan `.options`, and the PWM ramp written the way the demo
had it at the baseline (a `PULSE` with a width of 0).

| Setting | ngspice 42: spike / rail ripple | ngspice 47: spike / rail ripple |
|---|---|---|
| dual-fan options (reltol=2e-3, gear, max step 100 ns) | 0.080 A / 16 mV | 0.41 A / 53 mV |
| same, max step 20 ns | 0.10 A | 0.41 A |
| same, max step 5 ns | 0.535 A | 0.39 A |
| same, max step 1 ns (35 s) | 0.52 A | 0.48 A |
| reltol=1e-4, any max step from 100 ns to 1 ns | 0.536 A / 70 mV | 0.536 A / 70 mV |

* The spike is a model fact (0.536 A, both versions) that the default tolerance does not resolve.
  **A smaller max step alone does not fix it; a tighter reltol does**, at no real cost (0.4 s to 0.9 s).
* Rail ripple at the load with 0 Ω path: 45 mV converged. With 42 mΩ: 70 mV. So the converged model
  says the board costs more ripple than either version reported.
* Whether a 0.5 A, few-nanosecond spike is physical is a modelling question: the deck has no lead or
  trace inductance, and the gate is driven by an ideal step through 4.7 Ω.
* Root cause of the version split, found by the trace thread with this deck: the PWM ramp is
  `PULSE(0 1 0 {T-10n} 10n 0 {T})`. Up to ngspice 45, `PW=0` meant "stay high until the period ends";
  from 46 it is a zero-width pulse whose fall sets breakpoints, so the solver lands on the edge.
  `test_pulse_with_zero_width_means_what_this_ngspice_version_says` pins that per version. Since
  PR 120 no deck in the repo may hold a literal `PW=0`, so the fixture on disk has the explicit
  width and this as-found variant is generated from it.

### Reproducer 2: `buck12_pwm_load.cir` and `buck12_pwm_load_board.cir` (3 s each)

The dual-fan 12 V buck (TPS5430 macro, both output capacitors, the 220 µF bulk) with a clean 0.2 A,
25 kHz chopped load. The board version has the path Studio back-annotates for S2: PH to inductor
54 mΩ, capacitors to hub 27 mΩ, hub to load 15 mΩ, hub to FB sense 27 mΩ, pin and bus capacitance.

| | ngspice 42 | ngspice 47 |
|---|---|---|
| ideal, ripple at the load | 53.9 mV | 53.9 mV |
| board, ripple at the load | 61.1 mV (+13.2 %) | 62.0 mV (+15.0 %) |
| board, ripple at the capacitors | 52.7 mV | 53.6 mV |
| DC load instead of chopped: board vs ideal (measured at the baseline) | -0.2 % | -0.3 % |

The buck and the board path agree between versions (measured with the corrected ramp of PR 120;
the baseline ramp gave 61.8 and 62.2 mV). The +15 % is `0.2 A × 42 mΩ = 8.4 mV`: real
board physics for any chopped load that is not next to its capacitor. `pulsed_load_bank` (below)
is the same effect with an exact formula.

### After PR 120: what the fix changed

PR 120 wrote the demo's two sawtooth ramps with an explicit width (`PULSE(0 1 0 {T-10n} 10n 10n {T})`),
so the reset edge has breakpoints on every ngspice version. Measured again on the merged `main`:

| | ngspice 42 | ngspice 47 |
|---|---|---|
| `fan_pwm_spike`, dual-fan options: spike / rail ripple / rail in 20 MHz | 0.536 A / 69.1 mV / 10.8 mV | 0.547 A / 70.1 mV / 10.9 mV |
| same deck, ramp width 0 (`fan_pwm_spike_pw0`) | 0.080 A / 16.4 mV / 10.5 mV | 0.406 A / 53.0 mV / 10.8 mV |

The full dual-fan evaluation on the 24-bay board, same rows as the table at the top of this section:

| Sub-CCT | .meas | whole 42 | board 42 | Δ % | verdict | whole 47 | board 47 | Δ % | verdict |
|---|---|---|---|---|---|---|---|---|---|
| S1 | v5_pp | 0.0312 | 0.03202 | +2.6 | WARN | 0.03047 | 0.0304 | -0.2 | PASS |
| S1 | avdd_pp | 0.0008603 | 0.0009119 | +6.0 | WARN | 0.0008141 | 0.001065 | +30.9 | FAIL |
| S1 | ifan2_peak | 0.7645 | 0.7407 | -3.1 | WARN | 0.775 | 0.7491 | -3.3 | WARN |
| S2 | v12_pp | 0.04928 | 0.06394 | +29.8 | FAIL | 0.04917 | 0.06412 | +30.4 | FAIL |
| S2 | temp_amp_pp_s1 | 0.001601 | 0.002316 | +44.6 | FAIL | 0.001606 | 0.002316 | +44.2 | FAIL |
| S2 | temp_amp_pp_s4 | 0.0001615 | 9.298e-05 | -42.4 | FAIL | 0.0001615 | 8.463e-05 | -47.6 | FAIL |
| S2 | temp_out_pp_s4 | 8.368e-06 | 0.0008596 | +10173 | FAIL | 8.574e-06 | 0.0001103 | +1187 | FAIL |
| S2 | duty2_s2 | 0.3991 | 0.4113 | +3.1 | WARN | 0.3991 | 0.4113 | +3.1 | WARN |
| S2 | duty2_s3 | 0.1597 | 0.1649 | +3.2 | WARN | 0.1597 | 0.1649 | +3.2 | WARN |

* **The 12 V split is gone.** S2 `v12_pp` reads 63.9 and 64.1 mV on the board, +30 % on both versions,
  and whole-design `ifan2_peak` agrees (0.764 and 0.775 A).
* **It is now a FAIL on both versions**, because both resolve the spike and a raw peak-to-peak sees
  it. In a 20 MHz bandwidth the reproducer's rail reads 11 mV whichever way the ramp is written, so
  the row measures a 1.5 ns event more than it measures ripple. That is the open half of RS-1.
* **Two S1 verdicts still depend on the ngspice version**: `avdd_pp` is WARN (+6.0 %) on 42 and FAIL
  (+30.9 %) on 47, and `v5_pp` is WARN on 42 and PASS on 47. `temp_out_pp_s4` reads 860 µV on one
  and 110 µV on the other. These are small peak-to-peak rows (under 1 mV) and were not traced here.
* The fix does not make the spike robust against the solver settings; see the solver table in
  section 3.

## 2. New golden circuits

Each deck has its hand calculation in the header and in `golden_circuits.py`.

| Circuit | Stresses | Hand result |
|---|---|---|
| `pwm_rc_ripple` | PWM through 10 k / 100 nF | average `D V` = 1.320 V; ripple (exact exponential solution) 79.18 mV |
| `pwm_rc_ripple_1k` | same time constant at 1 k / 1 µF | same answer, so any board difference is path resistance |
| `pulsed_load_bank` | 220 µF / 120 mΩ feeding a 0.2 A, 25 kHz chopped load | `I ESR + I D (1-D) T / C` = 32.7 mV |
| `buck_esr_ripple` | open-loop buck, ESR-dominated output capacitor | `dI (ESR ‖ Rload)` = 32.8 mV |
| `boost_openloop` | open-loop synchronous boost 5 V to 10 V, 0.5 A | 10.00 V; `dI = Vin D/(L f)` = 0.125 A; `dV = Iout D/(f C)` = 56.8 mV |
| `opamp_slew` | follower, 4 V step and 20 mV step | 10 V/µs; rise `ln 9 / (2π GBW)` = 35.0 ns |
| `schmitt_trigger` | positive feedback around an op-amp tile | thresholds 2.7255 V and 2.2745 V, hysteresis 450.9 mV |

Hand vs ngspice 47 vs the Studio board (Δ % against the hand value):

| Circuit | Metric | Hand | ngspice | Δ % | rev1 | Δ % | t24 | Δ % | t24-mod | Δ % | t24-a4 | Δ % |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| pwm_rc_ripple | vavg | 1.32 | 1.32 | +0.00 | 1.32 | +0.00 | 1.32 | +0.00 | 1.32 | +0.00 | 1.32 | +0.00 |
| pwm_rc_ripple | ripple_pp | 0.07918 | 0.07923 | +0.05 | 0.1303 | +64.52 | 0.1302 | +64.47 | 0.1303 | +64.54 | 0.1303 | +64.55 |
| pwm_rc_ripple_1k | vavg | 1.32 | 1.32 | +0.00 | 1.32 | -0.00 | 1.32 | -0.00 | 1.32 | -0.00 | 1.32 | -0.00 |
| pwm_rc_ripple_1k | ripple_pp | 0.07918 | 0.07923 | +0.05 | 0.382 | +382.45 | 0.382 | +382.43 | 0.382 | +382.42 | 0.382 | +382.43 |
| pulsed_load_bank | vavg | 12 | 12 | -0.03 | 4.196 | -65.04 | 4.196 | -65.04 | 4.195 | -65.04 | 4.196 | -65.04 |
| pulsed_load_bank | ripple_pp | 0.03273 | 0.03281 | +0.24 | 23.28 | (RS-4) | 23.28 | | 23.29 | | 23.29 | |
| buck_esr_ripple | vout | 5 | 4.999 | -0.02 | refused |  | refused |  | refused |  | refused |  |
| buck_esr_ripple | il_pp | 0.6629 | 0.6632 | +0.05 | refused |  | refused |  | refused |  | refused |  |
| buck_esr_ripple | ripple_pp | 0.03282 | 0.03292 | +0.31 | refused |  | refused |  | refused |  | refused |  |
| boost_openloop | vout | 10 | 9.997 | -0.03 | 9.997 | -0.03 | 9.997 | -0.03 | 9.997 | -0.03 | 9.997 | -0.03 |
| boost_openloop | il_pp | 0.125 | 0.125 | +0.03 | 0.125 | +0.03 | 0.125 | +0.03 | 0.125 | +0.03 | 0.125 | +0.03 |
| boost_openloop | ripple_pp | 0.05682 | 0.05698 | +0.28 | 0.05698 | +0.28 | 0.05698 | +0.28 | 0.05698 | +0.28 | 0.05698 | +0.28 |
| opamp_slew | slew_v_per_us | 10 | 9.94 | -0.60 | 9.877 | -1.23 | 9.875 | -1.25 | 9.878 | -1.22 | 9.878 | -1.22 |
| opamp_slew | t_rise | 3.497e-08 | 3.514e-08 | +0.47 | 2.936e-08 | -16.04 | 3.154e-08 | -9.81 | 4.111e-08 | +17.57 | 3.878e-08 | +10.89 |
| schmitt_trigger | vth_hi | 2.725 | 2.727 | +0.04 | 2.727 | +0.07 | 2.728 | +0.09 | 2.728 | +0.09 | 2.728 | +0.09 |
| schmitt_trigger | vth_lo | 2.275 | 2.273 | -0.06 | 2.272 | -0.13 | 2.271 | -0.14 | 2.272 | -0.13 | 2.272 | -0.13 |
| schmitt_trigger | hyst | 0.4509 | 0.4534 | +0.55 | 0.4559 | +1.12 | 0.4566 | +1.26 | 0.4563 | +1.19 | 0.4563 | +1.19 |

Reading the table:

* **ngspice matches every hand value within 0.6 %**, on both versions (the version matrix below).
* **PWM filter (RS-3).** The average is exact; the ripple is not. Attribution (the golden suite's
  `strip_board`): with the switch resistors removed the board reads 79.1 mV, with them 130 mV; pin and
  bus capacitance change nothing. The capacitor's return goes through about 170 Ω of crosspoints
  (130 Ω to its node plus 43 Ω on the shared ground return), and each PWM edge steps the output by
  `V r/(R + r)`. `test_filter_cap_behind_switch_resistance_gains_esr_ripple` checks that formula
  against ngspice for 65, 130 and 173 Ω. A static check like the golden suite's `rc_lowpass` gain
  (-11 %) understates this: for ripple the switch resistance is the dominant term.
* **Chopped load (RS-4).** Studio accepts the circuit and then reports 4.2 V and 23 V of ripple
  instead of 12 V and 33 mV, because it routed the 20 V feed and the 0.2 A load through 65 Ω signal
  switches. The evaluation says FAIL, which is right, but the board should have refused it.
* **Buck with ESR.** Refused with `SWITCH_OVERCURRENT_RISK`, the G-2 fix working as intended.
* **Boost (RS-5).** Board equals ideal to the last digit because nothing is on the board: both
  switches are simulation-only, the inductor is a blank tile, and the capacitor and load are classed
  as a test fixture. Zero nets are routed, ERC has nothing to check, and `vout` and `ripple_pp` read
  PASS with no note (only `il_pp` says "partly simulated").
* **Follower step (RS-6).** Slew rate is fine. The small-signal rise is 16 % faster on Rev-1 and
  18 % slower on the modular 24-bay: the feedback wire's switch resistance and bus capacitance add
  a pole inside the loop, and the sign depends on the route. This is the first golden metric on
  which the board profiles disagree with each other by more than 2 %.
* **Schmitt trigger.** Passes everywhere (hysteresis +1.2 %).

## 3. Stress results

### Solver options

Each deck re-run with six settings: ngspice's defaults, the dual-fan options, `method=gear`,
`reltol=1e-2`, `reltol=1e-4`, and `reltol=1e-4 method=gear`. Spread = (max - min)/median.

| Deck | Metric | ngspice | default | dual-fan | gear | reltol 1e-2 | reltol 1e-4 | 1e-4 + gear | spread % |
|---|---|---|---|---|---|---|---|---|---|
| fan_pwm_spike | ipk_late | 47 | 0.6173 | 0.5465 | 0.5476 | 0.2919 | 0.5343 | 0.5363 | 60.12 |
| fan_pwm_spike | ipk_late | 42 | 0.6229 | 0.5363 | 0.5364 | 0.6172 | 0.5345 | 0.5358 | 16.49 |
| fan_pwm_spike | v12pp | 47 | 0.09795 | 0.07015 | 0.07133 | 0.04387 | 0.06981 | 0.07009 | 77.14 |
| fan_pwm_spike | v12pp | 42 | 0.09872 | 0.06908 | 0.06973 | 0.1133 | 0.06982 | 0.07004 | 63.29 |
| fan_pwm_spike | v12bw | 47 | 0.03094 | 0.01091 | 0.0109 | 0.01512 | 0.01098 | 0.01097 | 182.61 |
| fan_pwm_spike | v12bw | 42 | 0.0312 | 0.01078 | 0.0109 | 0.02866 | 0.01099 | 0.01096 | 186.04 |
| fan_pwm_spike | iavg | 47 | 0.02039 | 0.02047 | 0.02034 | 0.02041 | 0.0204 | 0.0204 | 0.63 |
| fan_pwm_spike | iavg | 42 | 0.02036 | 0.02034 | 0.02039 | 0.02042 | 0.02041 | 0.0204 | 0.37 |
| fan_pwm_spike_pw0 | ipk_late | 47 | 0.6376 | 0.4056 | 0.5359 | 0.1579 | 0.5337 | 0.5362 | 89.68 |
| fan_pwm_spike_pw0 | ipk_late | 42 | 0.2101 | 0.07981 | 0.5367 | 0.22 | 0.5345 | 0.5365 | 121.13 |
| fan_pwm_spike_pw0 | v12pp | 47 | 0.08231 | 0.05298 | 0.06975 | 0.02353 | 0.06995 | 0.07008 | 84.14 |
| fan_pwm_spike_pw0 | v12pp | 42 | 0.04427 | 0.01643 | 0.0697 | 0.04715 | 0.07152 | 0.07012 | 94.29 |
| fan_pwm_spike_pw0 | v12bw | 47 | 0.01417 | 0.01076 | 0.01091 | 0.01368 | 0.01098 | 0.01096 | 31.15 |
| fan_pwm_spike_pw0 | v12bw | 42 | 0.01332 | 0.01048 | 0.01096 | 0.01327 | 0.01099 | 0.01099 | 25.88 |
| fan_pwm_spike_pw0 | iavg | 47 | 0.02039 | 0.02028 | 0.02042 | 0.02064 | 0.02042 | 0.02041 | 1.72 |
| fan_pwm_spike_pw0 | iavg | 42 | 0.02034 | 0.02048 | 0.02043 | 0.02036 | 0.0204 | 0.0204 | 0.71 |
| buck12_pwm_load | v12_pp | 47 | 0.05501 | 0.05393 | 0.05529 | 0.05522 | stalls | 0.0567 | 5.02 |
| buck12_pwm_load | v12_pp | 42 | 0.05596 | 0.05392 | 0.05529 | 0.05403 | stalls | 0.05596 | 3.70 |
| buck12_pwm_load | v12_avg | 47 | 12.06 | 12.06 | 12.06 | 12.06 | stalls | 12.06 | 0.00 |
| buck12_pwm_load | v12_avg | 42 | 12.06 | 12.06 | 12.06 | 12.06 | stalls | 12.06 | 0.00 |
| buck12_pwm_load_board | v12_pp | 47 | 0.06219 | 0.06202 | 0.06173 | 0.06449 | stalls | 0.06478 | 4.92 |
| buck12_pwm_load_board | v12_pp | 42 | 0.06629 | 0.06106 | 0.0633 | 0.06654 | stalls | 0.06643 | 8.28 |
| pwm_rc_ripple | ripple_pp | 47 | 0.07923 | 0.07922 | 0.07922 | 0.07923 | 0.07923 | 0.07922 | 0.00 |
| pwm_rc_ripple | ripple_pp | 42 | 0.0792 | 0.07919 | 0.07919 | 0.0792 | 0.0792 | 0.07919 | 0.00 |
| pulsed_load_bank | ripple_pp | 47 | 0.03281 | 0.03281 | 0.03281 | 0.03281 | 0.03281 | 0.03281 | 0.00 |
| pulsed_load_bank | ripple_pp | 42 | 0.03281 | 0.03281 | 0.03281 | 0.03281 | 0.03281 | 0.03281 | 0.00 |
| buck_esr_ripple | ripple_pp | 47 | 0.03292 | 0.03292 | 0.03292 | 0.03292 | 0.03292 | 0.03292 | 0.01 |
| buck_esr_ripple | ripple_pp | 42 | 0.03292 | 0.03292 | 0.03292 | 0.03292 | 0.03292 | 0.03292 | 0.01 |
| boost_openloop | ripple_pp | 47 | 0.05698 | 0.05698 | 0.05698 | 0.05698 | 0.05698 | 0.05698 | 0.00 |
| boost_openloop | ripple_pp | 42 | 0.05698 | 0.05698 | 0.05698 | 0.05698 | 0.05698 | 0.05698 | 0.00 |
| schmitt_trigger | hyst | 47 | 0.4534 | 0.4532 | 0.4533 | 0.4533 | 0.4535 | 0.4535 | 0.07 |
| schmitt_trigger | hyst | 42 | 0.4534 | 0.4532 | 0.4533 | 0.4534 | 0.4535 | 0.4535 | 0.06 |
| opamp_slew | slew_v_per_us | 47 | 9.94 | 9.94 | 9.94 | 9.94 | 9.94 | 9.94 | 0.00 |
| opamp_slew | slew_v_per_us | 42 | 9.94 | 9.94 | 9.94 | 9.94 | 9.94 | 9.94 | 0.00 |
| opamp_slew | t_rise | 47 | 3.514e-08 | 3.51e-08 | 3.51e-08 | 3.514e-08 | 3.514e-08 | 3.51e-08 | 0.10 |
| opamp_slew | t_rise | 42 | 3.514e-08 | 3.51e-08 | 3.51e-08 | 3.514e-08 | 3.514e-08 | 3.51e-08 | 0.10 |
| ne555_astable | freq | 47 | 6796 | 6802 | 6801 | 6796 | 6803 | 6800 | 0.11 |
| ne555_astable | freq | 42 | 6796 | 6802 | 6801 | 6796 | 6803 | 6800 | 0.11 |
| diode_clipper | vmax | 47 | 0.6532 | 0.6532 | 0.6532 | 0.6532 | 0.6532 | 0.6532 | 0.00 |
| diode_clipper | vmax | 42 | 0.6532 | 0.6532 | 0.6532 | 0.6532 | 0.6532 | 0.6532 | 0.00 |
| bjt_ce_bias | gain | 47 | -33.01 | -33.01 | -33.01 | -33.03 | -33.01 | -33.01 | 0.05 |
| bjt_ce_bias | gain | 42 | -33.01 | -33.01 | -33.01 | -33.03 | -33.01 | -33.01 | 0.05 |
| buck_openloop | ripple_pp | 47 | 0.008846 | 0.00885 | 0.00885 | 0.008846 | 0.008846 | 0.00885 | 0.04 |
| buck_openloop | ripple_pp | 42 | 0.008846 | 0.008846 | 0.008846 | 0.008846 | 0.008846 | 0.008846 | 0.00 |
| buck_ripple | ripple_pp | 47 | 0.1563 | 0.1455 | 0.158 | 0.1559 | stalls | 0.15 | 7.99 |
| buck_ripple | ripple_pp | 42 | 0.18 | 0.1464 | 0.1525 | 0.1404 | stalls | 0.1532 | 25.99 |
| buck_ripple | il_pp | 47 | 1.843 | 1.892 | 1.874 | 1.841 | stalls | 1.893 | 2.77 |
| buck_ripple | il_pp | 42 | 1.83 | 1.892 | 1.852 | 1.919 | stalls | 1.897 | 4.71 |
| buck_ripple | vout | 47 | 4.908 | 4.927 | 4.907 | 4.908 | stalls | 4.918 | 0.41 |
| buck_ripple | vout | 42 | 4.907 | 4.923 | 4.908 | 4.932 | stalls | 4.917 | 0.49 |

"stalls" = no result within 90 s. For `buck12_pwm_load` the run is stuck at 1.706 ms of simulated time.
`v12bw` is the fan deck's rail through a 20 MHz single-pole limit, the way a scope set up for ripple sees it.
The fan, buck12 and `buck_ripple` rows were measured after PR 120; the rest at the baseline.

Reading it:

* Linear circuits, the open-loop converters, the op-amp, 555, diode and BJT decks: **spread 0.00 to 0.11 %**.
  Their ripple numbers can be trusted at any of these settings.
* `fan_pwm_spike_pw0` (the ramp as found): the spike is anywhere from 0.08 A to 0.64 A. Only the two
  `reltol=1e-4` columns agree with each other and across versions (0.535 A). The average current never
  moves (under 2 %).
* `fan_pwm_spike` (explicit ramp width, PR 120): the dual-fan options, gear and both `reltol=1e-4`
  columns now agree within 2.5 % on both versions (0.534 to 0.548 A). The spike is still not robust:
  ngspice's default trapezoidal method reads 0.62 A and rings, which triples the 20 MHz ripple
  (31 mV against 11 mV), and `reltol=1e-2` gives 0.29 A on 47 and 0.62 A on 42.
* The TPS5430 decks: `v12_pp` moves 4 to 8 % across settings and the golden `buck_ripple` 8 % on 47 and
  26 % on 42. Before PR 120 corrected the macro's ramp, `reltol=1e-2` on 47 locked the pulse-skip
  pattern into a different rhythm and read 0.74 V; that no longer happens. Average output voltage
  moves 0.5 % at most.
* `reltol=1e-4` on the default trapezoidal method still gives no result for any TPS5430 deck on either
  version.

### ngspice 47 against ngspice 42

Every golden and reproducer deck as written, on both versions. All 23 golden circuits and the
reproducers agree within 2 % on every metric except:

| Deck | Metric | ngspice 47 | ngspice 42 | 42 vs 47 |
|---|---|---|---|---|
| fan_pwm_spike_pw0 (ramp as found) | ipk_late | 0.4056 | 0.0798 | -80 % |
| fan_pwm_spike_pw0 (ramp as found) | v12pp | 0.05298 | 0.01643 | -69 % |
| buck_ripple (TPS5430 golden) | ripple_pp | 0.1563 | 0.1800 | +15.2 % |

With the explicit ramp width the fan spike agrees: `ipk_late` 0.5465 A on 47 and 0.5363 A on 42
(-1.9 %), `v12pp` 70.1 and 69.1 mV (-1.5 %), and 10.9 and 10.8 mV in a 20 MHz bandwidth. The buck
pair's largest difference is 1.5 % (`v12_pp` on the board). `buck_ripple` got its ramp corrected too:
its inductor ripple now agrees (1.843 and 1.830 A, was 3 % apart), while its output ripple is
further apart than before (was +4.9 %), because the two versions settle into different pulse-skip
patterns (RS-7).

`counter4` (XSPICE) needs an ngspice built with XSPICE; a plain source build of 42 lacks it and the
deck fails there with "unknown device type", which is a build option and not a Studio fault.

### Edge-case decks

38 decks, each wrong or extreme in one way. "Flags it" = the import report has a warning or error
about the problem. Every case finished in under a second. The contract tested: import and run answer
within seconds with a result or a clean refusal, never a Python traceback (one exception, `deep_parens`).

| Deck | What is wrong | Import report | Flags it | Runner |
|---|---|---|---|---|
| empty | empty file | nothing | n/a | refused: The deck has no analysis line (.op, .dc, .ac or .tran), so there is nothing to r… |
| only_comment | title line only | nothing | n/a | refused: The deck has no analysis line (.op, .dc, .ac or .tran), so there is nothing to r… |
| no_end | no .end line | nothing | n/a | ran: vb = 0.5 |
| crlf | Windows line endings | nothing | n/a | ran: vb = 0.5 |
| bom | UTF-8 byte-order mark | nothing | n/a | ran: vb = 0.5 |
| tabs | tabs instead of spaces | nothing | n/a | ran: vb = 0.5 |
| semicolon_comment | inline ; comment | nothing | n/a | ran: vb = 0.5 |
| long_line | 1.5 MB on one line | nothing | n/a | ran: vb = 0.5 |
| many_continuations | 20 000 continuation lines | nothing | n/a | ran: vb = 0.5 |
| unicode_ref | non-ASCII reference | nothing | n/a | ran: vb = 0.5 |
| title_is_element | no title line: SPICE swallows the first element (V1) as the title | nothing | **no** | ran: vb = 0.0 |
| duplicate_ref | two parts named R1 | nothing | **no** | fails (ngspice error) |
| negative_r | negative resistance | nothing | **no** | ran: vb = -1000000000.0 |
| huge_value | value overflows a double | nothing | **no** | ran: vb = 0.0 |
| nan_value | value is not a number | nothing | **no** | fails (ngspice error) |
| no_value | resistor without a value | nothing | **no** | ran: vb = 0.0 |
| one_node | resistor with one node | error: r1: needs 2 nodes, found 1; not imported. | yes | ran: vb = 0.0 |
| m_is_milli | 1M means 1 milliohm in SPICE | nothing | **no** | ran: vb = 0.999999 |
| no_ground | no node 0 anywhere | nothing | **no** | ran: vb = -0.24975 |
| voltage_source_loop | two sources fight over one node | nothing | n/a | fails: The circuit did not converge in ngspice (operating point or timestep failure). Che… |
| param_cycle | .param defined in a circle | nothing | **no** | fails (ngspice error) |
| param_undefined | undefined parameter | nothing | **no** | fails (ngspice error) |
| deep_parens | 3000 nested parentheses | TRACEBACK RecursionError: maximum recursion depth exceeded | **no** | fails (ngspice error) |
| self_subckt | subcircuit that instantiates itself | warning: x0 (loop): no catalog tile (x1: x1: x1: x1: x1: x1: x1: x1: x1: x1: x1… | **no** | fails: ngspice could not find a subcircuit definition: x0.x1.x1.x1.x1.x1.x1.x1.x1.x1.x1.x… |
| mutual_subckt | two subcircuits that instantiate each other | warning: x0 (aa): no catalog tile (x1: x1: x1: x1: x1: x1: x1: x1: x1: x1: x1: … | **no** | fails: ngspice could not find a subcircuit definition: x0.x1.x1.x1.x1.x1.x1.x1.x1.x1.x1.x… |
| unterminated_subckt | .subckt without .ends | warning: '.tran' inside subcircuit 'foo' kept in the subcircuit.; warning: '.me… | yes | refused: The deck has no analysis line (.op, .dc, .ac or .tran), so there is nothing to r… |
| include_cycle | include files that include each other | error: includes nested too deeply at 'b.inc'. | yes | fails: ngspice crashed (signal 11). Large decks can also hit the memory limit (2048 MB, T… |
| include_self | deck includes itself | error: includes nested too deeply at 'm.cir'. | yes | fails (ngspice error) |
| include_traversal | include outside the upload | error: '../../etc/passwd' was not uploaded with the deck; its definitions are m… | yes | refused: m.cir line 3: '../../etc/passwd' points outside the uploaded files. |
| long_node_name | 20 000-character node name | nothing | n/a | fails: ngspice crashed (signal 6). Large decks can also hit the memory limit (2048 MB, TE… |
| tran_zero_step | .tran with a zero step | nothing | n/a | fails (ngspice error) |
| tran_negative | .tran with a negative stop time | nothing | n/a | fails (ngspice error) |
| tran_garbage | .tran with words for numbers | nothing | n/a | fails (ngspice error) |
| meas_missing_node | .meas on a node that does not exist | nothing | n/a | fails: A .meas or .save line names a vector the circuit does not have: as. |
| meas_duplicate_name | two .meas with the same name | nothing | **no** | ran: vb = 0.5 |
| null_byte | NUL byte in the text | nothing | n/a | refused: 'm.cir' is not a text file. |
| bsource_div0 | B-source dividing by zero | nothing | n/a | ran: vb = 1e+35 |
| coupled_inductors | K coupling | warning: l1 (1m): inductor value has no tile (10 uh only). queued for a blank t… | n/a | ran: vb = 0.5 |

"n/a": nothing an importer could be expected to flag (the deck is fine, or only the simulator can tell).

### Scale

| Design | Parts | Sub-CCTs | Feasible | partition s | First issue |
|---|---|---|---|---|---|
| divider_bank(10) on rev1 | 21 | 5 | yes | 0.02 |  |
| divider_bank(10) on tessera-24-modular | 21 | 2 | no | 0.06 | S1: ERC fails (CROSSPOINT_OVERCURRENT) |
| divider_bank(25) on rev1 | 51 | 12 | yes | 0.09 |  |
| divider_bank(25) on tessera-24-modular | 51 | 3 | no | 0.12 | S1: ERC fails (CROSSPOINT_OVERCURRENT) |
| divider_bank(50) on rev1 | 101 | 25 | yes | 0.45 |  |
| divider_bank(50) on tessera-24-modular | 101 | 7 | no | 0.38 | S1: ERC fails (CROSSPOINT_OVERCURRENT) |
| divider_bank(100) on rev1 | 201 | 50 | yes | 3.6 |  |
| divider_bank(100) on tessera-24-modular | 201 | 13 | no | 1.6 | S1: ERC fails (CROSSPOINT_OVERCURRENT) |
| divider_bank(200) on rev1 | 401 | 100 | yes | 37.65 |  |
| divider_bank(200) on tessera-24-modular | 401 | 25 | no | 10.42 | S1: ERC fails (CROSSPOINT_OVERCURRENT) |
| follower_chain(4) on rev1 | 8 | 2 | yes | 0.01 |  |
| follower_chain(4) on tessera-24-modular | 8 | 1 | yes | 0.03 |  |
| follower_chain(8) on rev1 | 12 | 4 | yes | 0.02 |  |
| follower_chain(8) on tessera-24-modular | 12 | 1 | yes | 0.04 |  |
| follower_chain(16) on rev1 | 20 | 8 | yes | 0.05 |  |
| follower_chain(16) on tessera-24-modular | 20 | 2 | yes | 0.08 |  |
| follower_chain(32) on rev1 | 36 | 16 | yes | 0.19 |  |
| follower_chain(32) on tessera-24-modular | 36 | 4 | yes | 0.22 |  |
| gain_chain(4) on rev1 | 23 | 3 | yes | 0.02 |  |
| gain_chain(4) on tessera-24-modular | 23 | 1 | yes | 0.04 |  |
| gain_chain(8) on rev1 | 43 | 7 | yes | 0.06 |  |
| gain_chain(8) on tessera-24-modular | 43 | 2 | yes | 0.09 |  |
| gain_chain(16) on rev1 | 83 | 15 | yes | 0.24 |  |
| gain_chain(16) on tessera-24-modular | 83 | 4 | yes | 0.3 |  |
| inverter_chain(2) on rev1 | 10 | 1 | yes | 0.0 |  |
| inverter_chain(2) on tessera-24-modular | 10 | 1 | yes | 0.03 |  |
| inverter_chain(4) on rev1 | 16 | 1 | yes | 0.0 |  |
| inverter_chain(4) on tessera-24-modular | 16 | 1 | yes | 0.03 |  |
| inverter_chain(8) on rev1 | 28 | 2 | no | 0.0 | Feedback loop XU1, RI1, RF1, XU2, RI2, RF2, XU3, RI3 does not fit one… |
| inverter_chain(8) on tessera-24-modular | 28 | 2 | no | 0.03 | Feedback loop XU1, RI1, RF1, XU2, RI2, RF2, XU3, RI3 does not fit one… |

Parse and map take under 5 ms for every design in this table, and 0.13 s each for 5 000 dividers (10 001 parts).

Placement trials (`place_parts` calls) for the divider bank on Rev-1: 70, 265, 1 030 and 4 060 for
10, 20, 40 and 80 dividers. That is four times the work for twice the design, and each trial gets
slower as well.

### Many Sub-CCTs in series

`gain_chain(n)`: n stages of (non-inverting ×2, then a 10 k / 10 k divider), exact gain 1.

| Design | Sub-CCTs | evaluate s | worst per-Sub-CCT Δ % | rows that FAIL | recombined gain | recombine verdict |
|---|---|---|---|---|---|---|
| gain_chain(4) on rev1 | 3 | 1.1 | 1.53 | gain (RS-8) | 0.9617 | WARN |
| gain_chain(8) on rev1 | 7 | 2.3 | 1.53 | gain (RS-8) | 0.9127 | WARN |
| gain_chain(16) on rev1 | 15 | 4.8 | 1.53 | gain (RS-8) | 0.8222 | FAIL |

Each stage loses about 1.2 % (its divider sits outside the op-amp loop, behind switch resistance). Each
Sub-CCT is evaluated against the ideal waveform from the whole run, so each sees only its own 0.6 to 1.5 %
and passes; nothing on the per-Sub-CCT card shows that the chain as a whole is out of band.

### Long runs, cancel, limits

| Check | Result |
|---|---|
| Cancel during an evaluation with 31 queued runs (15 Sub-CCTs) | `DeckCancelled` 1.02 s after the flag was set at 1.0 s |
| Cancel of a run that needs 100 million steps | stops within a second |
| `.tran 10n 1` (100 million output rows) | ngspice cannot allocate; "ran out of memory" reported in under a second |
| Eight decks at the same time | each gets its own answer |
| 500 `.meas` lines in one deck | all 500 values returned |
| Timeout, output cap, memory cap | already covered by `test_deck_runner.py`; still pass |

## 4. Findings

Severity: High = can mislead a design decision or lets something unsafe through; Medium = wrong or
confusing but visible; Low = polish.

| ID | Sev | Finding | Evidence | Suggested fix |
|---|---|---|---|---|
| RS-1 | High | Nanosecond switching spikes are under-resolved at the dual-fan options, and the error depended on the ngspice version (PULSE `PW=0`). Replayed through path resistance, they flipped the S2 `v12_pp` verdict. **Version split fixed by PR 120** (explicit pulse widths, a deck-runner warning, no `PW=0` deck in the repo). Still open: the spike height follows the solver settings (0.29 to 0.62 A), and S2 `v12_pp` is now a FAIL on both versions because a raw peak-to-peak sees a 1.5 ns spike. | `fan_pwm_spike_pw0` and `fan_pwm_spike`; section 1 | Band-limit ripple measurements (a real scope has 20 MHz or 100 MHz): in 20 MHz the same rail reads 11 mV on every version. Run Sub-CCT evaluations with gear and `reltol` of 5e-4 or tighter |
| RS-2 | Info | A chopped load behind path resistance adds `I_step × R_path` to the ripple at the load. Real, version-independent. | buck pair; `test_pulsed_load_formula_with_path_resistance` | Show the load-to-capacitor path resistance in the Δ-audit note for power nets, so a +15 % is explained |
| RS-3 | High | A filter or bypass capacitor wired through crosspoints has 65 to 175 Ω of ESR: PWM-filter ripple +64 % (10 k) to +382 % (1 k). Same family as G-4, but far larger for ripple than for gain. | `pwm_rc_ripple*`; attribution | Extend the loop-local rule (ADR-003) to capacitors whose other end is ground or a rail: keep them on the tile or the RC bank with a direct return; warn when a capacitor's return crosses switches |
| RS-4 | High | A design of passives and sources is ERC'd at a nominal 3.3 V / 1 mA. A 20 V source and a 0.2 A current-source load go through CH446Q switches (±6 V, 15 mA) and ERC passes. `current_bound` only counts resistors to ground or a rail; source values are not read. | `pulsed_load_bank`; `BOARD_SHOULD_REFUSE` | Take net voltage from DC and pulse source values and their resistive neighbours; count current sources in `current_bound` |
| RS-5 | Medium | A Sub-CCT with no routed net is a PASS. The boost converter's `vout` and `ripple_pp` rows pass with no note although nothing is on the bench. | `test_a_design_with_nothing_on_the_board_is_not_a_plain_pass` | Verdict N/A (or a "simulated only" note on every row) when a measurement's nodes are all off the board |
| RS-6 | Medium | Follower feedback through the matrix moves the small-signal step by -16 % to +18 % depending on the profile and route. | `opamp_slew` | Treat the feedback wire of a unity-gain buffer as loop-local; otherwise report phase-margin loss |
| RS-7 | Medium | The TPS5430 macro is solver-sensitive: ripple moves 4 to 26 % between settings and 15 % between versions for `buck_ripple` (pulse-skip pattern, measured after PR 120 corrected the ramp), and `reltol=1e-4` with the default method stalls at 1.7 ms on both versions. Gear with the same tolerance finishes in 10 s. | solver table; `test_tps5430_*` | Keep `method=gear` for decks with this macro and say so in the deck; longer term, a controller model with a real error amplifier (G-7) |
| RS-8 | Medium | A `.meas ... PARAM` built from measurements in two Sub-CCTs is a FAIL row in every Sub-CCT ("ran in the whole design, no value on the board"), so the evaluation reads FAIL for a reason that is not the board. | `gain_chain`; `test_derived_measurement_across_subccts_is_not_a_fail_in_each` | Evaluate derived measurements only at recombination; show N/A with that note per Sub-CCT |
| RS-9 | Medium | Per-Sub-CCT audits do not add up: every cut passes within 0.6 %, the recombined chain is -8.7 % (8 stages) or -17.8 % (16). G-5 with numbers. | chain table | Add a recombined row to the Δ-audit summary, or propagate each Sub-CCT's board output into the next one instead of replaying the ideal waveform |
| RS-10 | Medium | Partition cost grows with the square of the part count in placement trials and about the cube in time: 200 dividers 38 s, 400 minutes. | scale table; `test_partition_work_grows_about_linearly_with_design_size` | Cache fit checks per unit type, merge identical units first, or cap trials; run partition as a job with progress and cancel |
| RS-11 | Medium | A chain of inverting stages is one "feedback loop": the resistors make it one strongly connected unit, so 8 stages fit no board although every op-amp output is a clean cut. | `inverter_chain(8)` | Cut loops at op-amp outputs (low-impedance driven nets) when forming units |
| RS-12 | Low | The same design can be feasible on Rev-1 and infeasible on the 24-bay board: more dividers share a Sub-CCT and their source net fails `CROSSPOINT_OVERCURRENT`; the partitioner does not split further to cure an ERC error. | `divider_bank(10)` | Feed ERC failures back into the merge cost |
| RS-13 | Medium | The importer accepts 13 kinds of wrong deck silently (no title line so the first element is dropped, duplicate names, negative, NaN or missing values, `1M`, no ground, circular or undefined parameters, recursive subcircuits, duplicate `.meas` names), and `map_design` raises `RecursionError` on 3000 nested parentheses. | edge table | A lint pass at import: one warning per case; catch the recursion and report it |
| RS-14 | Low | Runner messages: an include cycle crashes ngspice (signal 11) and the message blames the memory limit; a missing `.meas` node is reported as "as"; an unterminated 1 ns transmission line makes a 1 ms run take over 20 s. | edge table; `test_include_cycle_*`, `test_missing_measure_node_*` | Detect include cycles in `validate_bundle`; fix the vector-name parse; warn on `T` elements with a delay far below the time step |

Seen by other threads while this ran, listed so they are not lost (not verified here): the matrix
deck builder drops replayed coupled rails (`subcct_deck.py`, a shadowed `rails` variable), the S2
board deck has a floating node that makes ngspice 42 fall back to a transient operating point, and
the 519 µV `temp_out_pp_s4` on ngspice 42 is a solver glitch at 30.7 ms. The first two are
what [PR 122](https://github.com/spinnyballs/Tessera/pull/122) changes.

## 5. What is fragile, in order

1. **Anything measured as peak or peak-to-peak on a switching node.** It depends on reltol, the
   integration method, the ngspice version and where the load sits relative to its capacitor. Average
   values never moved by more than 0.1 % in any sweep.
2. **Capacitors and loads that reach their partner through switches.** The board model is doing its
   job here, but the import path places them there without a warning.
3. **ERC on designs without tiles.** Voltage and current are assumed, not read.
4. **Verdicts across Sub-CCTs.** A PASS per Sub-CCT is not a PASS for the chain, and a derived
   measurement is a FAIL everywhere.
5. **The partitioner beyond about 200 parts.**
6. **Import of malformed decks.** Never a crash or a hang (one traceback), but rarely a warning.

What did not break: averages and DC values, linear circuits under any solver setting, cancel and
limits, parallel runs, 10 000-part imports, CRLF, BOM, tabs, megabyte lines, 20 000 continuation lines.

## Not covered

* The daemon (HTTP and WebSocket) under load; these tests call the twin directly.
* Windows. The default tests are written to be portable and will run in the Windows CI job.
* Component tolerance and temperature corners: Studio has no corner or Monte Carlo run to stress yet.
* The partition endpoint's behaviour during a long partition (progress, cancel) was not checked.
