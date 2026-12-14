# Dual-fan S2: the three temperature-amplifier ripple FAILs

*Follow-up to the user guide's section 7 ("Still failing") and ADR-004 §4. Investigated 2026-12-13 on
ngspice 42 and 47, from waveforms of the whole design and of the S2 isolated and board decks.*

The Δ audit by Sub-CCT failed S2 on three readings of a few µV to 2 mV:

| `.meas` (all PP) | Window | Whole | Isolated | Board (main) |
| :-- | :-- | --: | --: | --: |
| `temp_amp_pp_s1`, INA output | 6–8 ms (fan 2 off) | 1.60 mV | 1.60 mV | 2.32 mV (+45 %) |
| `temp_amp_pp_s4`, INA output | 30–32 ms (fan 2 PWM) | 169 µV | 1.3 µV (42), 13 µV (47) | 84 µV (−50 %) |
| `temp_out_pp_s4`, ADC input | 30–32 ms | 8.5 µV | 1.3 µV (42), 11 µV (47) | 522 µV (42), 85 µV (47) |

For scale: the INA turns 1 °C into 27 mV (41 µV/°C × 666), so 2 mV is 0.07 °C and 100 µV is
0.004 °C. One ADS1115 code is 125 µV. None of these readings moves a temperature, a code or a fan
duty; every `temp_s*` and `code_t_s*` row passes.

## Short answer

None of the three is ripple from the 12 V rail, and none is the RC-bank ground return the earlier
notes suspected (that turned out to be a solver glitch). Each is one of these:

| Reading | What it actually measures | Verdict |
| :-- | :-- | :-- |
| `temp_amp_pp_s1` | Not ripple: the reference settling after power-up (`vref_ina` still drifts 1.6 mV in 6–8 ms). On the board the INA also leaks part of the rising 2.5 V common-mode voltage through the 65 Ω switch in front of its reference pin (the Finding 2 mechanism), so it drifts more | Measurement (the window catches start-up) plus a real but tiny board effect, the same one as Finding 2 |
| `temp_amp_pp_s4` | The whole design's 169 µV is real 25 kHz coupling through the design's `CPAR` (0.5 pF from fan 2's switch node to the thermocouple lead). The split put fan 2 in S1, so in S2 that capacitor's far end floated: no coupling at all in the isolated or board runs. The board's 84 µV was common-mode drift, not ripple | Split bug (fixed below) |
| `temp_out_pp_s4` | On ngspice 42 the board's 522 µV is one solver step at 30.68 ms on the RC-bank `GND_RETURN` lane; with `reltol=5e-4`, or on ngspice 47, the same deck gives 97 µV, of which 85 µV is the drift above. The real ground-return share is about 13 µV | Solver artifact, plus a small real shared-return effect (fixed below) |

Two deck bugs turned up on the way, both fixed here:

1. **Board decks dropped the replayed rails.** In `build_subcct_deck` a local list in the matrix branch
   shadowed the `rails` parameter, so every board deck lost the rails the evaluation replays from the
   whole run. The S2 board ran `v3v3` and `v1v8` as DC from t = 0 and gave the 24 V input no replay at
   all (only the local bench-supply model loaded by S2), while the isolated deck replayed all three.
2. **A floating node broke the board run's start.** With `fan2_n` connected to nothing but `CPAR`,
   ngspice 42 hit a singular matrix, gmin and source stepping failed, and it fell back to a transient
   start from all-zero capacitors. That accident made the board's start-up look like the whole
   design's even though its rails were DC.

## How it was checked

- Decks: the real Δ audit (`evaluate_partition`, S2 only) with its decks dumped, then each deck rerun
  in plain ngspice writing `temp_amp`, `temp_out`, `vcm`, `vref_ina`, the INA reference pin, the
  `GND_RETURN` hub and the RC-bank pins to a raw file.
- Each window split into a linear drift (fit) and what is left (detrended PP and spectrum).

| Window, deck (ngspice 42) | PP | Linear drift | Detrended PP | Main content |
| :-- | --: | --: | --: | :-- |
| `temp_amp` 6–8 ms, whole | 1601 µV | 1502 µV | 450 µV | exponential settling (500 Hz bin = window length) |
| `temp_amp` 6–8 ms, board | 2316 µV | 2297 µV | 159 µV | same, steeper |
| `temp_amp` 30–32 ms, whole | 169 µV | 3 µV | 171 µV | 25 kHz (fan 2 PWM) and harmonics |
| `temp_amp` 30–32 ms, isolated | 1.3 µV | 1.3 µV | 0 | nothing (coupling lost) |
| `temp_amp` 30–32 ms, board | 84 µV | 84 µV | 8 µV | drift only |
| `temp_out` 30–32 ms, board | 522 µV | 85 µV | 466 µV | one −0.5 mV step at 30.68 ms |

The board's common-mode leak: the INA reference pin sits 8.9 mV above `vref_ina` (the difference
stage's current through the 65 Ω hop), and that offset follows the common-mode voltage `vcm`, which is
still rising toward 2.5 V (its divider has a 7.6 ms time constant). Over 30–32 ms `vcm` rises 11 mV
and `temp_amp` drifts 84 µV (0.75 %); over 6–8 ms `vcm` rises about 310 mV, which with the reference
settling gives the 2.3–3.9 mV board readings. It is the same mechanism that makes the settled
reading 3.2 % high (Finding 2), and the same fix (a Kelvin tap at the reference pin, or the reference
buffer on the project tile) removes both.

Solver tolerance check on the S2 board deck (`temp_out_pp_s4`): stock options (`reltol=2e-3`,
`vntol=10u`) 522 µV on ngspice 42; `vntol=1u` 522 µV; `reltol=5e-4` 97 µV; ngspice 47 stock
85–97 µV. `reltol=1e-4` does not finish (timestep too small at 2.56 ms in the fan driver). The
deck's tolerance on a 1.35 V node is about 2.7 mV, so readings of a few µV move with ngspice version
and options: the isolated `temp_amp_pp_s4` is 1.3 µV on 42 and 13 µV on 47 for the same deck.

## What changed

| Fix | Where | Effect on S2 |
| :-- | :-- | :-- |
| Board decks keep the replayed rails (`rails` no longer shadowed) | `subcct_deck.py`; test `test_board_decks_keep_the_replayed_rails` | Board start-up now follows the whole design. `temp_s1` +0.14 % → −0.71 % (still PASS). `v12_pp` −6.9 % → −6.5 % on 42, +29.8 % → +30.7 % on 47: not the cause of the 47 difference (that is the PULSE breakpoint change, see the ngspice 42 vs 47 thread) |
| A stray coupling capacitor's far end is replayed from the whole run through a sim-only `coupling` port (no instrument, no cost, no SIM-ONLY warning); recombine keeps one copy and counts no cable | `partitioner.py`, `subcct_eval.py`, `recombine.py`, `design_report.py`, Studio port lists; `test_coupling_ports.py` | Isolated `temp_amp_pp_s4` 1.3 µV → 175 µV (+3.3 %), `temp_out_pp_s4` 1.3 → 9.4 µV. The floating node and its singular matrix are gone |
| Grounded RC-bank parts (filter caps, pull-downs, divider bottoms) go on a PT-G4 in a spare analog bay and return on its GND pad; with no spare bay they stay on the banks, so what fits does not change | `placer.py`; tests in `test_subcct_deck.py` | S2 has no `GND_RETURN` lane; uses 8 of 9 analog bays (was 7). `duty2_s2` +3.0 % WARN → +1.7 % PASS |

## What still fails, and why that is expected

After the fixes (ngspice 42 / 47; whole-design values from the same runs):

| `.meas` | Whole | Isolated | Board | Why |
| :-- | --: | --: | --: | :-- |
| `temp_amp_pp_s1` | 1.60 / 1.61 mV | 1.60 / 1.62 mV | 3.95 / 3.97 mV | Start-up drift; the board adds the common-mode leak through the reference hop (Finding 2) |
| `temp_amp_pp_s4` | 169 / 162 µV | 175 / 176 µV | 1.72 / 1.71 mV | On the board the thermocouple is an AWG through the matrix (50 Ω source) instead of a low-impedance sensor, so the same 0.5 pF coupling makes about 10 times the spike. Real only if the coupling existed on the bench, which it does not: `CPAR` is a parasitic of the target PCB |
| `temp_out_pp_s4` | 8.5 / 8.6 µV | 9.4 / 19 µV | 296 / 293 µV | Follows `temp_amp` through the 1 kΩ / 100 nF filter. The isolated 19 µV on ngspice 47 is solver noise (it read 11 µV there even with no coupling at all) |

Other S2 rows: every `temp_s*` and `code_t_s*` stays within 0.72 % (PASS) on both versions;
`duty2_s2` +3.0 % WARN → +1.7 / +1.8 % PASS; `duty2_s3` +3.2 % → +2.2 / +2.4 % (WARN); the
`v(pwm2)` waveform 6.6 % → 5.8 / 5.6 %. `v12_pp` is unchanged in kind (−6.5 % on 42, +30.7 % on 47;
that difference is the ngspice 46 PULSE breakpoint change, handled in its own thread).

The isolated column now agrees with the whole design (within 3 % and 11 %), so the split is no
longer the problem. What is left is the board, and it is either the known reference-pin issue or the
bench's thermocouple stand-in. Both are far below one ADC code's worth of temperature.

## The ripple band filter (added after the findings above)

Roshan asked for a filter that can be switched on and set to a band. The Δ audit and recombine now
score PP and RMS rows through a band chosen in Studio (full band, scope 20 MHz, ripple only
2 kHz–20 MHz, or custom corners; per-row overrides). Each side is a second-order filter with its
−3 dB point at the corner, run on ngspice's own time steps for the whole, isolated and board runs
alike; ngspice's own values stay on the row. New designs start at 20 MHz. Two checks run whatever the
band: a ⚡ flag when a PP row's full-band value is more than 1.2 times its value below 20 MHz (with the
run, time and width; board decks have no trace inductance, so the real board decides), and the
zero-length rows ngspice 47 writes at tight steps are left out. See the user guide, step 6.

S2 on this branch (main's PULSE fix merged), board Δ against the whole design:

| `.meas` | Full band (42 / 47) | Scope 20 MHz (42 / 47) | Ripple 2 kHz–20 MHz (47) |
| :-- | :-- | :-- | :-- |
| `v12_pp` | +30 % FAIL (both) | −7.3 % / −5.4 % WARN, ⚡ 1.0 ns at 14.4 / 14.6 ms in the board run (63–64 mV full band, 46 mV below 20 MHz) | −2.6 % WARN |
| `temp_amp_pp_s1` | +147 % FAIL | +146 % FAIL (no spike: it is drift) | **+5.5 % WARN** (36 µV whole, 38 µV board) |
| `temp_amp_pp_s4` | +960 % FAIL | +975 % FAIL | +1080 % FAIL (152 µV vs 1.8 mV) |
| `temp_out_pp_s4` | +3400 % FAIL | +3400–3650 % FAIL | +2060 % FAIL (8.3 µV vs 178 µV) |
| `avdd_pp` | PASS | PASS (−0.2 / −0.1 %) | PASS (−0.3 %) |

So the band settles two of the four: `v12_pp` was the nanosecond spike (flagged, not scored at
20 MHz) and `temp_amp_pp_s1` was start-up drift (gone above 2 kHz). The two segment-4 rows stay FAIL in
every band because the extra board signal is in band: the 25 kHz `CPAR` coupling into a 50 Ω AWG
stand-in for the thermocouple. That one is about the bench's stand-in, not the matrix, and only the
real board can confirm it.

Open, for Roshan:

- **How to judge tiny ripple rows.** A relative band (2 % / 10 %) on a 10 µV reading fails on solver
  noise. Options: a per-row absolute floor the user sets (e.g. 0.5 mV, or one ADC code), an automatic
  floor from the deck's own tolerances, or measuring `temp_amp_pp_s1` after the reference settles
  (the window is part of the reference design).
- **Finding 2's fix** (Kelvin tap or reference buffer on the INA project tile) would also remove the
  board's extra start-up drift.
