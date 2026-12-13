# What the dual-fan 12 V ripple really is

2026-12-13. Ground-truth study for the dual-fan Sub-CCT S2 row `v12_pp`
(`.meas tran v12_pp PP v(v12) FROM=14m TO=15m`), which read **+30 % (FAIL) on ngspice 47 and
−7 % (WARN) on ngspice 42** on the board against 49.8 mV in the whole design.

This note answers what the number should be. Two sibling notes cover the rest: why ngspice 42 and
47 differ (a change in what `PULSE(... PW=0 ...)` means, PR 120) and the three temperature-amplifier
ripple rows (PR 122).

## Answers

| Question | Answer |
|---|---|
| Ideal circuit, as the deck models it | **50.0 mV pp** (+0.5 / −1.7 mV over every solver setting tried, on ngspice 42 and 47). The hand calculation gives 45.9 mV per buck pulse and 48.8 mV for a pulse that starts as the fan switches off, so about 50 mV in a 1 ms window. |
| A real TPS5430 in this circuit | About **10 mV pp** (hand estimate: 3.4 mV of 500 kHz ripple plus 6.7 mV of fan chopping). The deck's macro pulse-skips, which is finding G-7 of the audit. The 50 mV describes the macro. |
| On the board, at the output capacitors | **47 mV at the deck's settings on both versions** (46.8 on 42, 47.1 on 47). Converged, the board model has two stable patterns: 48 mV or 53 mV. |
| On the board, at the E-load node, raw | 46.4 mV (42) or 64.7 mV (47). The difference is one 0.5 A, 1 ns current spike per fan period that 42 steps over and 47 resolves. Converged, both versions give 64 to 72 mV. |
| On the board, at the E-load node, in a 20 MHz scope bandwidth | **46.3 mV (42) and 46.9 mV (47): −6 %** at the deck's settings. The cross-check thread's Xyce runs of the same decks give 47.3 to 47.5 mV. Converged, it follows the caps: 47 to 56 mV. |
| Is 42 or 47 closer to the truth? | Neither is wrong about the whole design (49.80 and 49.85 mV). For the raw board number, 47 is the converged answer of the model as written and 42 is under-resolved. 42's reading happens to equal what a scope would show, because the spike it misses is not something a 20 MHz measurement sees. |
| Does the board deck model the 12 V path correctly? | Yes for DC and up to a few MHz: 42 mΩ between the caps and the load, feedback sensed at the bus. No for nanosecond events: the path has no inductance and the load is an ideal current source, so a 1 ns spike becomes a clean `I × R` dip that no bench would show. |
| Should the tolerance or the window change? | The window is fine. Peak-to-peak of this rail is reproducible to about ±5 %, so 2 % cannot be met by the reference itself; a wider band for ripple rows was proposed and **declined by the maintainer on 2026-12-13: the band stays PASS ≤ 2 %, WARN ≤ 10 %**. A WARN on a ripple row is therefore expected. See [Recommendations](#recommendations). |

## 1. Hand calculation

`ripple-ground-truth/ripple_ground_truth.py hand` reproduces this section without SPICE: the
inductor pulse from the converter's own equations, and the output capacitor network (Co1 47 µF /
80 mΩ, Co2 10 µF / 5 mΩ, CFB2 220 µF / 0.12 Ω) as an exact state-space system.

The deck's TPS5430 macro does not regulate by duty cycle. At each 500 kHz clock it compares FB with
the reference and either fires one pulse of fixed on-time (feed-forward duty `1.1 × 12 / 24 = 0.55`)
or skips.

- On-time 1097 ns, peak inductor current 1.30 A, fall time 1048 ns, charge per pulse 1.40 µC.
- The load in the measurement window is 25.6 mA (fan 2 averages 20.5 mA, the preload takes 5 mA),
  so the buck fires once every 54 µs: one pulse in 27 clock cycles.
- One such pulse lifts the output **45.9 mV**. Most of it is the 1.3 A peak across the capacitors'
  ESRs.
- The fan draws a supply current that ramps from 25 to 78 mA during its 16 µs on-time and is zero
  otherwise. A pulse that starts on the clock edge where the fan switches off lifts the output
  **48.8 mV**, because the capacitors recover from the 78 mA at the same moment.
- A 1 ms window holds about 18 buck pulses and 25 fan periods. Its peak-to-peak is the largest lift
  plus the sag under it: about **50 mV** when a pulse lands on a fan switch-off, 47 to 48 mV when
  none does.

For a real fixed-frequency TPS5430 at 25.6 mA the same network gives discontinuous conduction at
10 % duty (208 ns, 0.25 A peak): 3.4 mV of 500 kHz ripple. Fan chopping adds 6.7 mV at 25 kHz if the
loop only supplies the mean current. That is about 10 mV, a fifth of the macro's number.

## 2. Convergence of the ideal circuit

A mini deck of the 12 V section alone (bench source, buck, capacitors, the real fan driver and fan;
`ripple_ground_truth.py mini M0`) reproduces the whole design and runs in seconds. v12 peak-to-peak
over 14 to 15 ms, mV:

| Method, reltol / TMAX | ngspice 42 | ngspice 47 as `.meas` reads it | ngspice 47 without zero-length steps | Fan spike 42 / 47, A |
|---|---|---|---|---|
| gear, 2e-3 / 100n (the deck) | 50.56 | 50.23 | 50.23 | 0.081 / 0.506 |
| gear, 2e-3 / 20n | 49.63 | 49.77 | 49.77 | 0.236 / 0.506 |
| gear, 2e-3 / 5n | 49.93 | **59.10** | 50.24 | 0.515 / 0.506 |
| gear, 2e-3 / 1n | 48.65 | **54.25** | 49.53 | 0.523 / 0.528 |
| gear, 1e-3 / 20n | 50.11 | 49.81 | 49.81 | 0.237 / 0.537 |
| gear, 1e-4 / 20n | 50.21 | 50.22 | 50.22 | 0.537 / 0.537 |
| gear, 1e-4 / 5n | 50.10 | **63.34** | 52.34 raw, 49.84 at 20 MHz | 0.537 / 0.537 |
| gear, 1e-5 / 20n | 50.55 | 50.47 | 50.47 | 0.534 / 0.534 |
| gear, 1e-5 / 1n | 48.32 | **66.67** | 48.79 | 0.534 / 0.534 |
| trap, 2e-3 / 100n | 51.37 | 49.77 | 49.77 | 0.541 / 0.433 |

- **Converged ideal ripple: 50.0 mV, +0.5 / −1.7 mV.** At reltol 1e-4 with TMAX 4 to 5 n, eight runs
  over both versions give 49.84 to 50.29 mV.
- **Solver settings alone move the reading by about ±2 %.** That is the size of the PASS band.
- **ngspice 47's own `.meas` is wrong at small TMAX** (bold). Where a fan PWM breakpoint and a buck
  clock breakpoint fall on the same instant, 47 writes up to nine rows with the same time stamp that
  hold discarded trial values (v12 jumps of −22 to +20 mV in zero time). `PP` takes them as data.
  ngspice 42 writes zero-length steps too, without outliers in this window.

The whole design (two bucks, all loads, to 15 ms) agrees:

| Setting | Run time 42 / 47, s | v12 pp 42 / 47 | v5 pp 42 / 47 | avdd pp 42 / 47 | Fan-2 spike 42 / 47, A |
|---|---|---|---|---|---|
| gear, 2e-3 / 100n (the deck) | 55 / 59 | 49.38 / 49.91 | 31.31 / 30.01 | 0.861 / 0.844 | 0.080 / 0.556 |
| gear, 1e-3 / 100n | 102 / 106 | 49.35 / 49.68 | 31.91 / 30.71 | 0.904 / 0.836 | 0.080 / 0.535 |
| gear, 2e-3 / 20n | 114 / 124 | 48.95 / 49.42 | 30.76 / 31.85 | 0.778 / 0.889 | 0.546 / 0.556 |
| gear, 1e-4 / 100n | 413 / 413 | 49.80 / 49.71 | 32.06 / 31.46 | 0.872 / 0.859 | 0.533 / 0.536 |
| gear, 1e-4 / 20n | 359 / 333 | 49.72 / 49.56 | 32.20 / 30.45 | 0.872 / 0.723 | 0.533 / 0.536 |
| trap, 2e-3 / 100n | 108 / 117 | 50.41 / 49.15 | 33.17 / 32.24 | 0.955 / 1.051 | 0.356 / 0.627 |

Spread over these twelve runs: `v12_pp` 2.9 %, `v5_pp` 10 %, `avdd_pp` 38 %. Inside one run the
1 ms windows from 11 to 15 ms differ by up to 8 % for v12 (ngspice 42 at the deck's settings: 45.8
to 49.7 mV), 4 % for v5 and 19 % for avdd. Tightening reltol to 1e-4 makes the versions agree on the
fan spike and costs 7 times the run time; it does not make the 5 V and analog ripple agree.

Band-limiting to 20 MHz changes none of these whole-design numbers by more than 0.1 mV. In the whole
design the spike lands on the 5 mΩ ceramic and is 2.4 mV tall.

The cross-check thread ran the same whole deck in Xyce 7.10: 50.90 mV (+2.2 %).

## 3. The fan turn-on spike

At every 25 kHz turn-on the fan driver's MOSFET pulls the switch node from 12.4 V to ground in about
a nanosecond and charges the junction capacitance of the SS14 freewheel diode.

- Converged on both versions: **0.537 A peak, about 1 ns wide, about 0.5 nC**.
- At the deck's settings ngspice 42 reads 0.080 A (it crosses the edge in one step) and ngspice 47
  reads 0.51 to 0.56 A. PR 120 found the cause: ngspice 46 changed the meaning of a zero pulse width
  in `PULSE`, which adds breakpoints at the PWM ramp's fall.
- The charge is physical. The 1 ns width is not: the deck has no lead or trace inductance and an
  ideal gate drive. A real AO3400 through 4.7 Ω would most likely spread it over several
  nanoseconds (an estimate, not simulated).
- `ifan2_peak` (`MAX i(VIS2)`) measures this spike, not fan inrush. It reads 0.59 to 0.64 A on
  ngspice 42 and 0.76 A on 47; the design README quotes 0.60 A as fan 2's peak current. Band-limited to 20 MHz,
  to 1 MHz, or through a 1 µs median, the largest fan-2 current is **0.265 A** on both versions (at
  8.975 ms, as the fan starts).

## 4. The board

In Studio's S2 board deck the output capacitors and CFB2 sit on the inductor tile's output pin. A
star of power switches joins that pin (27 mΩ), the E-load (15 mΩ) and the TPS5430's sense pin
(27 mΩ) at a bus hub. The switch node crosses the board too (27 + 27 mΩ, 190 pF). Fan 2 lives in the
other Sub-CCT, so its current is replayed at the E-load node as a PWL current source.

Studio's own S2 board deck at the deck's settings, v12 over 14 to 15 ms, mV:

| Deck built from the whole run on | At the caps | E-load raw (`v12_pp`) | E-load 100 MHz | E-load 20 MHz |
|---|---|---|---|---|
| ngspice 42 (replayed spike 0.080 A) | 46.79 | 46.35 | 46.35 | 46.33 |
| ngspice 47 (replayed spike 0.556 A) | 47.06 | **64.71** | 48.56 | 46.92 |

The capacitors see the same ripple on both versions. The whole difference is at the E-load node:
its minimum on ngspice 47 is a dip to 12.031 V at 14.719 997 ms, a fan turn-on, while the caps stay
at 12.054 V. That is `0.556 A × 42 mΩ = 23 mV` for half a nanosecond.

Hand checks of the spike (section 2 of the script) against the converged mini board:

| Quantity | Hand | Simulated |
|---|---|---|
| Raw dip at the E-load node: 0.537 A × (42 + 4.5 mΩ) | 25.0 mV | 24.8 to 24.9 mV |
| Raw dip at the caps: 0.537 A × 4.5 mΩ | 2.4 mV | 2.40 mV |
| Dip at the E-load node in 100 MHz | 10 to 12 mV | 9.2 mV |
| Dip at the E-load node in 20 MHz: 0.5 nC × 46.5 mΩ / 7.96 ns | 2.9 mV | 2.91 mV |
| Fan current step at the E-load node: 78 mA × 42 mΩ | 3.3 mV | 2.8 to 3.5 mV |
| DC drop caps to E-load: 25.6 mA × 42 mΩ | 1.08 mV | 1.0 to 1.1 mV |

Just before each fan turn-on the E-load node sits at least 8.8 mV above the window's lowest point.
The 2.9 mV and 9.2 mV dips therefore do not reach the minimum; only the raw 25 mV dip adds to the
peak-to-peak, by about 16 mV.

### Why the caps read −6 %

It is real behaviour of the board model, and it is a change of pattern rather than a smaller pulse.
In the ideal circuit several of the 18 buck pulses in a window start on the clock edge where the
fan switches off (the 48.8 mV pulses of section 1), and every 1 ms window has some. In Studio's board
deck none do, on either version, so every pulse is a 45 to 46 mV one and the window reads 47 mV.

Edits to Studio's S2 board deck (ngspice 47; ngspice 42 agrees within 0.6 mV except where noted):

| Change | At the caps, mV | Buck pulses on a fan switch-off, 14 to 15 ms |
|---|---|---|
| None | 47.06 | 0 |
| Switch-node path resistance shorted | 46.81 | 0 |
| Switch-node path capacitance removed | 46.87 | 0 |
| V12 star shorted | 50.17 | 3 |
| Load moved to the caps pin | 50.24 | 2 |
| Feedback divider moved to the caps pin | 49.63 | 2 |

The star does it. With the load beyond the 27 mΩ caps branch and the feedback on the hub, the hub
recovers by about 0.6 mV as the fan current starts to fall inside the comparator's 20 ns sample
window, which is about half the margin a pulse on that edge has. Such pulses become rare and can
vanish.

### Converged board ripple

The mini board (`ripple_ground_truth.py mini M3`, the board as Studio models it), reltol 1e-4:

| Pattern | At the caps | E-load 20 MHz | E-load 100 MHz | E-load raw |
|---|---|---|---|---|
| A buck pulse lands on a fan switch-off in the window | 52.4 to 53.0 | 55.7 to 56.0 | 55.8 to 56.1 | 71.0 to 71.8 |
| None does | 47.9 to 48.2 | 47.3 to 47.9 | 47.8 to 48.2 | 63.5 to 63.9 |

- On the same pattern ngspice 42 and 47 agree within 0.5 mV.
- Which pattern a run lands on is not reproducible. ngspice 47 gives the lower one at TMAX 5 n and
  the upper one at 4 n, with the same deck.
- The upper pattern is 53 mV, not 50, because at tight steps the switch node's ring against the
  190 pF of the board path survives between pulses and spreads the peak current from 1.25 to 1.36 A.
  At the deck's settings the solver damps that ring.

So the honest statement of the board's 12 V ripple in a scope bandwidth is **47 to 56 mV, that is
−6 % to +12 %**, depending on pulse timing that neither the solver nor a bench controls.

### What the missing inductance hides

The back-annotation computes 5.5 nH per bay branch and 4 nH for the E-load branch, and Sub-CCT decks
leave them out (`include_inductance=False`). Putting them in (`mini M4`) does not give a better
ripple number:

- At fan turn-on the E-load node (22.5 pF behind 9.5 nH) rings between 6.4 and 18.4 V at about
  0.5 GHz. Peak-to-peak is 12 V raw, 4.5 V in 100 MHz, 0.9 V in 20 MHz, on both versions, converged.
- The hub rings 5.5 V, FB swings ±0.29 V around the reference, and the comparator fires on
  whichever phase the sample catches. At the deck's settings the buck then fires at every fan
  turn-on and the output climbs to 12.16 V.

Leaving the inductance out is the right choice for now. It does mean a board deck is not a model of
anything faster than a few MHz, in either direction.

### Where CFB2 sits

The design comment calls CFB2 (220 µF) the local bulk capacitor at the fan feed. The schematic puts
it on net `v12`, and the partitioner put it with the buck's capacitors, on the far side of the cut
from the fan. Moving it to the E-load node (`mini M5`) lowers the E-load ripple to 41 to 44 mV in
20 MHz and raises the caps ripple to 52 to 56 mV, since only 57 µF is left at the inductor. The raw
spike dip only falls from 25 to 18 mV, because CFB2's 0.12 Ω ESR is larger than the path it
bypasses. Decoupling that belongs to a load in another Sub-CCT is a placement question the
partitioner cannot answer from the netlist.

## 5. The three temperature-amplifier rows

Checked in less depth; PR 122 has the fixes.

- **`temp_amp_pp_s1`** (whole 1.60 mV, board 2.32 mV, +44 %) is not ripple. Its maximum is at exactly
  8.000 ms and its minimum at 6.000 ms in every deck: it measures the reference divider still
  settling. Real 25 kHz content is under 1 µV in all three decks.
- **`temp_amp_pp_s4`** (whole 162 µV) is real in the whole design: 63 µV of 25 kHz from the
  deliberate 0.5 pF coupling `CPAR fan2_n tc_p`. In both S2 decks the aggressor `fan2_n` belongs to
  S1 and is not a port, so `CPAR` hangs on a floating node. The isolated 12.5 µV and board 84 µV
  are replay error and a start-up ramp, not coupling.
- **`temp_out_pp_s4`** (whole 8.6 µV) is the same signal after the 1 k / 100 n filter, and converged
  in the whole design in spite of `vntol=10u`. The board's 519 µV on ngspice 42 is one −454 µV event
  at 30.680 ms.
- The floating node also makes the DC operating point singular. ngspice logs `singular matrix:
  check node fan2_n`, fails gmin and source stepping, and starts the board deck from a "transient op" with
  the reference capacitors empty (3.3 mV where the solved point is 2.507 V).

## Recommendations

1. **Compare ripple rows in a 20 MHz measurement bandwidth** (first-order low-pass on the solver's
   own samples, in the whole, isolated and board runs alike). It is how supply ripple is measured
   on a bench, it removes the version difference (46.3 and 46.9 mV), and it ignores zero-length
   solver rows. 5 MHz reads the same; 100 MHz still lets 9 mV of the spike through. The ripple
   filter being added to the Δ audit does this.
2. **Ripple rows keep the standard band: PASS ≤ 2 %, WARN ≤ 10 %** (maintainer's decision,
   2026-12-13). The proposal was PASS ≤ 10 %, WARN ≤ 25 %, because the reference itself moves by
   2.9 % (12 V), 10 % (5 V) and 38 % (analog rail) across solver settings and the board's 12 V
   ripple is two-valued over a 17 % range. With the band unchanged, read a WARN on a ripple row as
   "within solver scatter" unless it persists with the 20 MHz filter on and at tighter solver
   settings; a FAIL with the filter on is worth a look.
3. **Keep the 14 to 15 ms window.** A longer window does not remove the two patterns. If one stable
   number per rail is wanted, measure RMS ripple or the median peak-to-peak per PWM period rather
   than the extreme over the window.
4. **Drop zero-length rows before taking any peak-to-peak or maximum** from ngspice output, also
   when the filter is off. ngspice 47's own `.meas` is off by up to 17 mV on the ideal deck.
5. **Reference design:** read `ifan2_peak` band-limited (0.265 A) or rename it, and correct the
   0.60 A in the README. Move `temp_amp_pp_s1` off the settling tail or detrend it. Replace the
   TPS5430 macro before drawing ripple conclusions about the real converter (G-7).
6. **Board model:** say in the user guide that board decks carry no path inductance, so readings
   faster than a few MHz are not predictions. An E-load replay should not contain content the
   instrument cannot produce; a bandwidth for the E-load is a hardware decision still to be made.
7. **Sub-CCT decks:** an element whose other node belongs to another Sub-CCT must not float, and a
   `singular matrix` or `Transient op started` in the log should fail the run (PR 122).

## Reproducing

```bash
cd docs/investigations/ripple-ground-truth
python ripple_ground_truth.py hand                       # sections 1, 3 and the hand column of 4
python ripple_ground_truth.py mini                       # M0..M5 at the deck's settings, a few seconds each
python ripple_ground_truth.py mini --converged M0 M3     # reltol 1e-4, TMAX 5n, about a minute each
python ripple_ground_truth.py mini --ngspice /path/to/other/ngspice
```

ngspice 42 and 47 were both built from source for this study
(`.github/scripts/install-ngspice-linux.sh`, and the same script with the version changed). The
mini deck gives its PWM ramp a 1 ps pulse width so that both versions read it the same way. The
Studio numbers come from `evaluate_partition` on `dual_fan_demo.cir`, profile `tessera-24`, main at
b863f32, with every deck Studio wrote saved and re-run with the waveforms kept.
