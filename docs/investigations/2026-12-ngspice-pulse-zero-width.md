# Why the dual-fan 12 V ripple read +30 % on ngspice 47 and -7 % on ngspice 42

Investigation, 2026-12-13. Scope: the simulator. A sibling investigation covers what the
physically right ripple value is.

## The symptom

In the dual-fan demo, the Δ audit row `v12_pp` of Sub-CCT S2 (the 12 V buck) compares the ripple
on the board with the ripple in the whole design. On ngspice 47 it read **+29.8 % (FAIL)**, on
ngspice 42 **-6.9 % (WARN)**, with the same deck and the same Studio code. ngspice 47 is what the
Windows desktop app bundles and what CI builds; ngspice 42 is what Ubuntu 24.04 installs.

## Root cause

**ngspice 46 changed what a `PULSE` source with a pulse width of 0 means, and the demo deck's two
sawtooth ramps were written with a width of 0.** Confidence: high. It is confirmed in the ngspice
source, by flipping the meaning in both directions on the full design, and on a 1 s reproducer on
six ngspice versions.

| | `PULSE(V1 V2 TD TR TF 0 PER)` |
|---|---|
| ngspice 45 and older | 0 means "not given", so PW = TSTOP. The source rises, holds V2, and jumps back to V1 when the period wraps. After the first period it sets **no breakpoints at all**. |
| ngspice 46 and newer (47 for current sources) | 0 means zero width. The source rises, falls in TF, and has a breakpoint at every corner. This is what LTspice does. |

The change is in `src/spicelib/devices/vsrc/vsrcload.c` and `vsrcacct.c`
(`VSRCcoeffs[5] != 0.0 ? ... : ckt->CKTfinalTime` became `>= 0.0 ? ... : 0.0`); the release notes
call it "Improve parameterization for V PULSE source". Current sources got the same change one
release later, in 47.

The deck's fan PWM generator is a comparator on a 25 kHz sawtooth:

```spice
Vrmp rmp gnd PULSE(0 1 0 {1/FPWM-10n} 10n 0 {1/FPWM})
Bp2  p2 gnd V=v(d2,gnd) > v(rmp,gnd) ? v(vdd,gnd) : 0
```

Fan 2 turns on when the sawtooth resets. What happens at that instant:

1. The AO3400 low-side MOSFET turns on and charges the junction capacitance of the SS14 flyback
   diode (110 pF to 12 V) through a few tens of milliohms. In this model that is a supply-current
   spike of about **0.54 A, 1.5 ns wide**, once per PWM period.
2. On ngspice 42-45 the reset has no breakpoint. The solver crosses it in one step of 30-70 ns
   (TMAX is 100 ns) and the spike is smeared to 0.05-0.08 A.
3. On ngspice 46-47 the reset has breakpoints. The solver walks through it in 0.2-1 ns steps and
   the spike appears (0.41-0.56 A at the deck's `reltol=2e-3`).

The Δ audit captures the fan-2 current in the whole-design run and replays it into S2 as a current
source at the E-load node. On the board that node is about 42 mΩ of switch and bus away from the
buck's output capacitors; in the whole design it sits directly on them (5 mΩ ESR). So the spike
adds about 18 mV to the board's peak-to-peak and almost nothing to the reference:

![Fan current at one turn-on edge on ngspice 42 and 47, and the 12 V rail on the board](img/2026-12-pulse-zero-width.png)

## Which side moves

Only the stimulus that is replayed into S2. The reference ripple and the board model do not.

| Check | Result |
|---|---|
| Whole-design `v12_pp` (the reference) | 49.80 mV on 42, 49.85 mV on 47 |
| Whole-design `ifan2_peak` | 0.635 A on 42, 0.760 A on 47 |
| Fan-2 current replayed into S2, peak in the 14-15 ms window | 0.080 A from the 42 run, 0.559 A from the 47 run; same average (20.5 mA) |
| The S2 board deck built from the 47 run, simulated on 42 / 46 / 47 | 64.0 / 65.2 / 64.7 mV: the board run does not care which ngspice runs it |
| PR 117's switch-current probes | not involved (already ruled out) |

## Proof

**Bisect.** ngspice 42, 43, 44, 45, 46 and 47 were built from the official source tarballs with
`.github/scripts/install-ngspice-linux.sh`'s configure line. On the reproducer
(`virtual-bench/tests/fixtures/fan_pwm_spike.cir` with the old ramp line) 42 to 45 agree to the
last digit and the result moves between 45 and 46:

| Ramp line | 42 | 43 | 44 | 45 | 46 | 47 |
|---|---|---|---|---|---|---|
| `... 10n 0 {1/25k})` as the deck had it | 0.080 A | 0.080 | 0.080 | 0.080 | **0.406** | 0.406 |
| `... 10n 8m {1/25k})` old meaning spelled out (PW = TSTOP) | 0.080 | 0.080 | 0.080 | 0.080 | 0.080 | 0.099 |
| `{1/25k-10n} 10n 10n {1/25k})` the fix: rise, hold, reset on a breakpoint | 0.536 | 0.536 | 0.536 | 0.536 | 0.546 | 0.546 |

(Fan supply-current peak, `ipk_late`, at the deck's `reltol=2e-3`. With `reltol=1e-4` the first
row gives 0.535-0.537 A on every version, so 0.54 A is what the model says once the edge is
resolved.)

**Flip on the full design.** The whole dual-fan Δ audit of S2, with only the two ramp lines changed:

| Deck | ngspice | reference | board | Δ |
|---|---|---|---|---|
| as it was (PW = 0) | 42 | 49.80 mV | 46.35 mV | -6.9 % |
| as it was (PW = 0) | 47 | 49.85 mV | 64.71 mV | +29.8 % |
| old meaning spelled out (PW = 32m) | **47** | 49.16 mV | 46.85 mV | **-4.7 %** |
| explicit width, ramp falls in 10 ns | **42** | 50.38 mV | 63.53 mV | **+26.1 %** |

Spelling out the old meaning makes 47 read like 42; giving the pulse a real width makes 42 read
like 47.

## What else changed between 45 and 47 (checked, not the cause)

A read of the source diffs, to make sure nothing else is hiding behind the PULSE change:

- **46: "Equalise the last two time steps before a breakpoint"** (`dctran.c`): always on, no
  switch. It moves the time grid around every breakpoint slightly. Averages move in the 6th digit.
- **46: voltage-based truncation error** (`newtrunc`): off by default, and not compiled into these
  builds.
- **46: `.meas` prints 6 significant digits** instead of 7 (variable `measureprec`). Cosmetic.
- **47: device convergence tests are honoured** (`niconv.c`). Up to 46 a failed B-source, diode or
  MOSFET convergence test was overwritten by the node test. Expect a few more iterations at
  comparator edges on 47; no visible change here.
- **47: `^` with a negative base in B-sources** no longer takes the absolute value. The demo deck
  does not use it.
- VDMOS (default KP, capacitance scaling with `m`), diode and switch models: no change that
  touches a part of this deck. KLU is compiled in from 43 but only used with `.options klu`.

## What the number means

The PULSE change explains the version difference. Three more things came out that matter for
reading this row at all:

1. **Raw peak-to-peak is mostly the spike.** Passing the board-run `v(v12)` through a single-pole
   low-pass (computed on the solver's own time points) gives:

   | Bandwidth | Board ripple | Reference ripple | Δ |
   |---|---|---|---|
   | as simulated | 64.0-65.2 mV | 49.8 mV | +29 to +31 % |
   | 100 MHz | 47.9-48.9 mV | 49.8 mV | -2 to -4 % |
   | 20 MHz (the usual scope setting for ripple) | 46.1-47.2 mV | 49.8 mV | -5 to -7 % |
   | 5 MHz | 46.0-47.2 mV | 49.7 mV | -5 to -7 % |

   In any real measurement bandwidth the board costs about 6 %, which is what ngspice 42 reported,
   for the wrong reason. The +30 % is a 1.5 ns event that the model contains and that ngspice 46+
   resolves. Whether a real fan lead (tens of nH) lets it exist is a question for the true-value
   investigation, not for the simulator.
2. **The spike is at the edge of what `reltol=2e-3` resolves.** How the reset edge is written
   moves it between 0.39 and 0.55 A on one ngspice version. A ramp that falls in 10 ns puts the
   comparator flip in the middle of the fall, off any breakpoint, and reads 0.44-0.48 A depending
   on the version. A ramp that holds and resets *on* a breakpoint reads 0.536-0.546 A on every
   version, within 2 % of the converged value, at no extra run time. That is the form the fix
   uses. Tightening the solver instead (`trtol=1`) also makes the versions agree on the whole
   design even with the old ramp lines (`ifan2_peak` 0.745 A on 42, 0.749 A on 47), but the run
   takes about 3x as long.
3. **The reference `v12_pp` itself is sensitive.** The TPS5430 macro regulates by pulse skipping,
   so its peak-to-peak over a 1 ms window depends on which cycles happen to fire. One of the nine
   reference runs made for this investigation read 46.2 mV where the others read 49.2-50.4 mV.
   Treat single-digit-percent changes of this row as noise.
4. **The board model has no answer for a 1.5 ns event.** Sub-CCT board decks are built without
   series inductance (`include_inductance=False` in `subcct_deck.py`): the 12 V path is 27 mΩ +
   15 mΩ and a few pF, while the route itself is listed with 11 nH. Half an amp rising in half a
   nanosecond across 11 nH is not an 18 mV resistive drop. So the +30 % is the product of a model
   event at the edge of the solver's resolution and a board model that is only valid well below
   100 MHz. Neither is wrong for what it was built for; the row just measures outside both.

## The fix in this PR

1. **The demo deck and the fixtures never use a PULSE width of 0.** The two ramps in
   `dual_fan_demo.cir` and the three fixtures with the same idiom are now
   `PULSE(0 1 0 {T-tf} tf tf T)`: rise, hold the top for a few ns, reset at the period. This is the
   waveform ngspice 42-45 always produced from the old lines, now with a breakpoint on the reset on
   every version. A test keeps zero-width pulses out of the repo's decks.
2. **Studio warns about them in uploaded decks.** A transient run whose deck has a PULSE source
   with a literal width of 0 gets a warning that names the sources and the ngspice version that
   ran, says the two meanings, and says how to write the pulse so that every version agrees.
3. **Tests.** `test_pulse_zero_width.py` covers the detection, the warning, and both behaviours on
   the reproducer (it passes on ngspice 42, 45, 46 and 47; on the old-style line it asserts the
   behaviour that belongs to the ngspice that is running, so a third behaviour would be noticed).

With the fix, the full dual-fan Δ audit of S2 reads:

| ngspice | reference `v12_pp` | board | Δ | `ifan2_peak` |
|---|---|---|---|---|
| 42 | 49.28 mV | 64.13 mV | +30.1 % (FAIL) | 0.764 A |
| 47 | 49.17 mV | 64.12 mV | +30.4 % (FAIL) | 0.775 A |

Both versions now agree to 0.01 mV on the board, every row of the S2 audit has the same verdict on
both, and the run takes as long as before (141 s and 145 s for the whole design). Both say FAIL,
because both now resolve the spike. That is the honest reading of this model with a raw
peak-to-peak measurement; see the recommendations for what to do about the row.

## Found next to it

The parallel investigation of the S2 temperature-amplifier rows found that board decks drop the
replayed supply rails: in `build_subcct_deck` a local variable shadows the `rails` argument, so
the S2 board deck holds 3.3 V and 1.8 V at DC and does not replay the 24 V input, while the
isolated deck replays all three. That can move the board column by a few percent on every version.
It is not the version difference (one and the same board deck reads 64.0, 65.2 and 64.7 mV on
ngspice 42, 46 and 47) and is fixed in that investigation's PR, not here.

## Recommendations

1. **Merge the deck fix and the warning** (this PR). It removes the version dependence.
2. **Measure ripple in a stated bandwidth.** A raw `.meas PP` on a switching rail reports
   whatever nanosecond event the solver happens to resolve. Either measure the demo's ripple rows
   through a 20 MHz RC (two parts on the measured node) or have the Δ audit band-limit waveforms
   before it compares peak-to-peak rows. With that, this row is about -6 % (WARN) on every
   version. This changes what the design measures, so it is left to the true-value investigation
   and to the maintainer.
3. **Keep ngspice 47 as the reference version.** CI and the Windows app already use it. The Linux
   package depends on the distribution's ngspice (42 on Ubuntu 24.04); after this PR the two agree
   on the repo's decks, and uploaded decks with zero-width pulses get the warning.
4. **Do not tighten the demo deck's solver options for this.** `trtol=1` makes versions agree
   without the deck fix, but costs about 3x in run time, and the deck fix gets the same agreement
   for free.

## How to reproduce

```bash
# build an ngspice version next to the system one (about 3 min each)
.github/scripts/install-ngspice-linux.sh /opt/ngspice47      # edit VERSION/SHA256 for others

# the 1 s reproducer, old-style ramp line: 0.08 A up to ngspice 45, 0.41 A from 46
sed 's|^Vrmp .*|Vrmp rmp 0 PULSE(0 1 0 {1/25k-10n} 10n 0 {1/25k})|' \
    virtual-bench/tests/fixtures/fan_pwm_spike.cir > /tmp/zero_pw.cir
/opt/ngspice47/bin/ngspice -b /tmp/zero_pw.cir | grep ipk_late

# the tests, against any version
cd virtual-bench && NGSPICE_BIN=/opt/ngspice47/bin/ngspice pytest -q tests/test_pulse_zero_width.py
```

The reproducer deck was first cut down from the demo by the parallel "Reproduce ripple and
stress-test Studio" investigation, which also showed independently that the board run does not
move and the replayed fan current does.
